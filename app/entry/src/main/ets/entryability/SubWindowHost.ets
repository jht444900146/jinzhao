// SPDX-License-Identifier: GPL-3.0-or-later
// Rebuilt subwindow coordinator. Each instance belongs to exactly one WindowStage.
import { window } from '@kit.ArkUI';
import { hilog } from '@kit.PerformanceAnalysisKit';
import engineNapi from 'libentry.so';

class SubWindowRequest {
  id: number;
  child: window.Window | undefined = undefined;
  storage: LocalStorage = new LocalStorage();

  constructor(id: number) {
    this.id = id;
    this.storage.setOrCreate('blenderWindowId', id);
  }
}

export default class SubWindowHost {
  private stage: window.WindowStage;
  private active: boolean = true;
  private requests: Map<number, SubWindowRequest> = new Map();

  constructor(stage: window.WindowStage) {
    this.stage = stage;
  }

  public dispatch(kind: number, id: number, w: number, h: number, title: string): void {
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
    this.active = false;
    this.requests.forEach((request: SubWindowRequest) => {
      this.retire(request, true, true);
    });
  }
}
