// SPDX-License-Identifier: GPL-3.0-or-later
// Rebuilt subwindow coordinator. Each instance belongs to exactly one WindowStage.
import { window } from '@kit.ArkUI';
import { pointer } from '@kit.InputKit';
import { hilog } from '@kit.PerformanceAnalysisKit';
import engineNapi from 'libentry.so';

// Losing OS window activation need not move focus between ArkUI components.
class InputWatch {
  private target: window.Window;
  private listening: boolean = false;
  private densityListening: boolean = false;
  private densityListener: (density: number) => void;
  private lastDpi: number = 0;
  private ticket: number = 0;
  private windowId: number;
  private displayListening: boolean = false;
  private displayListener: (displayId: number) => void;
  private revision: number = 0;

  private checkScreen(expected: number): void {
    if (!this.listening || !this.displayListening) return;
    try {
      const current = this.target.getWindowProperties().displayId;
      if (current !== undefined && current !== expected) return;
    } catch (e) {
      // Window density itself can still be accessible on limited devices.
    }
    this.updateDensity(this.windowId, this.readDensity());
  }

  private readDensity(): number {
    try {
      return this.target.getWindowDensityInfo().systemDensity;
    } catch (e) {
      return 0;
    }
  }

  private updateDensity(id: number, density: number): void {
    if (!Number.isFinite(density) || density < 0.5 || density > 4) return;
    const dpi = Math.max(96, Math.round(96 * density));
    if (this.ticket > 0) {
      // Native code also caches samples received before surface readiness.
      engineNapi.setWindowDpi(id, this.ticket, dpi);
    } else if (this.lastDpi !== dpi && this.listening) {
      engineNapi.refreshWindowDpi(id);
    }
    this.lastDpi = dpi;
  }
  private listener: (event: window.WindowEventType) => void;

  constructor(target: window.Window, id: number) {
    this.target = target;
    this.windowId = id;
    this.displayListener = (displayId: number): void => {
      if (!this.listening || !this.displayListening) return;
      const revision = ++this.revision;
      // Allow window properties to settle once. Never poll or reuse a stopped watch.
      Promise.resolve().then(() => {
        if (this.revision === revision) this.checkScreen(displayId);
      });
    };
    this.densityListener = (density: number): void => {
      if (!this.listening || !this.densityListening) return;
      this.updateDensity(id, density);
    };
    this.listener = (event: window.WindowEventType): void => {
      if (this.listening && (event === window.WindowEventType.WINDOW_INACTIVE ||
          event === window.WindowEventType.WINDOW_HIDDEN)) {
        engineNapi.releaseWindowInput(id);
      } else if (this.listening && event === window.WindowEventType.WINDOW_ACTIVE) {
        this.updateDensity(id, this.readDensity());
      }
    };
    target.on('windowEvent', this.listener);
    // Only arm callbacks after subscription succeeds. A failed registration
    // can leave an already queued callback for a subsequently reused ID.
    if (typeof engineNapi.beginWindowDpi === 'function' && typeof engineNapi.setWindowDpi === 'function') {
      this.ticket = engineNapi.beginWindowDpi(id);
    }
    this.updateDensity(id, this.readDensity());
    this.listening = true;
    try {
      target.on('displayIdChange', this.displayListener);
      this.displayListening = true;
    } catch (e) {
      hilog.warn(0, 'Jinzhao3D_SubWin', 'Display change events unavailable');
    }
    try {
      target.on('systemDensityChange', this.densityListener);
      this.densityListening = true;
    } catch (e) {
      hilog.warn(0, 'Jinzhao3D_SubWin', 'Density events unavailable, checking on window activation');
    }
  }

  stop(): void {
    if (!this.listening) return;
    this.listening = false;
    ++this.revision;
    if (this.ticket > 0) {
      engineNapi.setWindowDpi(this.windowId, this.ticket, 0);
      this.ticket = 0;
    }
    if (this.displayListening) {
      this.displayListening = false;
      try {
        this.target.off('displayIdChange', this.displayListener);
      } catch (e) {
        hilog.warn(0, 'Jinzhao3D_SubWin', 'Display listener already unavailable');
      }
    }
    if (this.densityListening) {
      this.densityListening = false;
      try {
        this.target.off('systemDensityChange', this.densityListener);
      } catch (e) {
        hilog.warn(0, 'Jinzhao3D_SubWin', 'Density listener already unavailable');
      }
    }
    try {
      this.target.off('windowEvent', this.listener);
    } catch (e) {
      hilog.warn(0, 'Jinzhao3D_SubWin', 'Window event listener already unavailable');
    }
  }
}

class SubWindowRequest {
  watch: InputWatch | undefined = undefined;
  id: number;
  child: window.Window | undefined = undefined;
  storage: LocalStorage = new LocalStorage();

  constructor(id: number) {
    this.id = id;
    this.storage.setOrCreate('blenderWindowId', id);
  }
}

export default class SubWindowHost {
  private mainWatch: InputWatch | undefined = undefined;
  private stage: window.WindowStage;
  private active: boolean = true;
  private requests: Map<number, SubWindowRequest> = new Map();

  constructor(stage: window.WindowStage) {
    this.stage = stage;
    try {
      this.mainWatch = new InputWatch(stage.getMainWindowSync(), 0);
    } catch (e) {
      hilog.warn(0, 'Jinzhao3D_SubWin', 'Main window falling back to component blur');
    }
  }

  // Runs on the existing ArkUI callback. Use the target window's own
  // controller. A closed child must never fall back to the main window.
  private cursor(id: number, style: number): void {
    if (!this.active || !Number.isInteger(id) || id < 0) return;
    try {
      const target = id === 0 ? this.stage.getMainWindowSync() : this.requests.get(id)?.child;
      if (!target) return;
      const controller = target.getUIContext().getCursorController();
      if (style === 1) {
        controller.setCursor(pointer.PointerStyle.WEST_EAST);
      } else if (style === 2) {
        controller.setCursor(pointer.PointerStyle.NORTH_SOUTH);
      } else {
        controller.restoreDefault();
      }
    } catch (e) {
      // Surface teardown can precede the final ArkUI notification.
    }
  }

  public dispatch(kind: number, id: number, w: number, h: number, title: string): void {
    if (kind === 2) {
      this.cursor(id, w);
      return;
    }
    if (!this.active || id <= 0 || !Number.isInteger(id)) return;
    if (kind === 1) {
      const request = this.requests.get(id);
      if (request) this.retire(request, false, true);
      return;
    }
    if (kind !== 0 || this.requests.has(id)) return;
    if (w <= 0 || h <= 0) {
      this.failed(id);
      return;
    }
    const request = new SubWindowRequest(id);
    this.requests.set(id, request);
    this.open(request, w, h, title).catch(() => {
      if (!this.current(request)) return;
      hilog.error(0, 'Jinzhao3D_SubWin', 'Cannot open window %{public}d', id);
      this.retire(request, true, true);
    });
  }

  private current(request: SubWindowRequest): boolean {
    return this.active && this.requests.get(request.id) === request;
  }

  private failed(id: number): void {
    try {
      engineNapi.reportSubWindowFailure(id);
    } catch (e) {
      hilog.error(0, 'Jinzhao3D_SubWin', 'Cannot notify GHOST for window %{public}d', id);
    }
  }

  private async dispose(child: window.Window, id: number): Promise<void> {
    try {
      await child.destroyWindow();
    } catch (e) {
      hilog.error(0, 'Jinzhao3D_SubWin', 'Cannot destroy window %{public}d', id);
    }
  }

  private retire(request: SubWindowRequest, notify: boolean, destroy: boolean): void {
    if (this.requests.get(request.id) !== request) return;
    // Remove before invoking either side. Native or window close hooks may re-enter.
    this.requests.delete(request.id);
    request.watch?.stop();
    request.watch = undefined;
    if (notify) this.failed(request.id);
    const child = request.child;
    request.child = undefined;
    if (child && destroy) this.dispose(child, request.id);
  }

  private async open(request: SubWindowRequest, w: number, h: number, title: string): Promise<void> {
    const id = request.id;
    const options: window.SubWindowOptions = {
      title: title.length > 0 ? title.replace(/\bBlender\b/gi, '今朝3D') : `今朝3D ${id}`,
      decorEnabled: true,
      isModal: false,
      maximizeSupported: true
    };
    const child = await this.stage.createSubWindowWithOptions(`blender_sub_${id}`, options);
    if (!this.current(request)) {
      await this.dispose(child, id);
      return;
    }
    request.child = child;
    try {
      request.watch = new InputWatch(child, id);
    } catch (e) {
      hilog.warn(0, 'Jinzhao3D_SubWin', 'Child window falling back to component blur');
    }
    child.on('subWindowClose', () => {
      if (this.current(request)) this.retire(request, true, false);
      return false;
    });
    await child.resize(w, h);
    if (!this.current(request)) return;
    await child.loadContent('pages/SubWindowPage', request.storage);
    if (!this.current(request)) return;
    await child.showWindow();
  }

  public shutdown(): void {
    if (!this.active) return;
    this.cursor(0, 0);
    this.active = false;
    this.mainWatch?.stop();
    this.mainWatch = undefined;
    this.requests.forEach((request: SubWindowRequest) => {
      this.retire(request, true, true);
    });
  }
}
