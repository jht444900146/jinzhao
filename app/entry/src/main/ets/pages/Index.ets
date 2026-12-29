// entry/src/main/ets/pages/Index.ets

import { common } from '@kit.AbilityKit';
import { hilog } from '@kit.PerformanceAnalysisKit';
import engineNapi from 'libentry.so';
import EntryAbility from '../entryability/EntryAbility';

const DOMAIN = 0x0000;
const TAG = 'Jinzhao3D_Index';

const POLL_INTERVAL_MS = 100;
const MAX_WAIT_MS = 120000;

enum SplashPhase {
  CopyingFiles = 1,   // 阶段1: 拷贝 rawfile
  InitializingEngine = 2,  // 阶段2: Blender_Init 中
  Done = 3,
  Failed = 4,
}

class PageLifetime {
  active: boolean = true;
}

@Entry
@Component
struct Index {
  private ctrl: XComponentController = new XComponentController();

  @State phase: SplashPhase = SplashPhase.CopyingFiles;
  @State statusText: string = '正在准备今朝3D资源…';
  private datafilesNotified: boolean = false;

  private pollTimer: number = -1;
  private pollElapsed: number = 0;
  private pollGeneration: number = 0;
  private lifetime: PageLifetime | undefined = undefined;

  aboutToAppear(): void {
    if (this.lifetime) this.lifetime.active = false;
    const lifetime = new PageLifetime();
    this.lifetime = lifetime;
    hilog.info(DOMAIN, TAG, 'aboutToAppear: register sub-window callback');
    // 把 SubWindow 回调注册给 napi
    try {
      const host = EntryAbility.subWindows;
      engineNapi.registerSubWindowCallback(
        (kind: number, id: number, w: number, h: number, title: string) => {
          if (lifetime.active && host && host === EntryAbility.subWindows) {
            host.dispatch(kind, id, w, h, title);
          } else if (kind === 0) {
            engineNapi.reportSubWindowFailure(id);
          }
        }
      );
    } catch (e) {
      hilog.error(DOMAIN, TAG, 'registerSubWindowCallback failed');
    }
    this.startPolling();
  }

  aboutToDisappear(): void {
    if (this.lifetime) this.lifetime.active = false;
    this.stopPolling();
  }

  private startPolling(): void {
    this.stopPolling();
    this.pollElapsed = 0;
    this.phase = this.datafilesNotified ? SplashPhase.InitializingEngine : SplashPhase.CopyingFiles;
    this.statusText = this.datafilesNotified ? '正在等待引擎就绪...' : '正在准备今朝3D资源…';
    this.watchStartup(POLL_INTERVAL_MS);
  }

  private watchStartup(interval: number): void {
    const generation = this.pollGeneration;
    this.pollTimer = setInterval(() => {
      if (!this.lifetime?.active || generation !== this.pollGeneration) return;
      this.pollElapsed += interval;
      if (EntryAbility.preparationFailed) {
        this.phase = SplashPhase.Failed;
        this.statusText = '未能准备脚本或 Python 运行库。请核对资源清单。';
        this.stopPolling();
        return;
      }

      try {
        const failure: string = engineNapi.getStartupError();
        if (failure.length > 0) {
          this.failStartup(failure);
          return;
        }
        if (!this.datafilesNotified && EntryAbility.datafilesReady) {
          const problem: string = engineNapi.prepareRuntime(EntryAbility.filesDir);
          if (problem.length > 0) {
            hilog.error(DOMAIN, TAG, 'Resource check failed: %{private}s', problem);
            this.failStartup('今朝3D运行资源检查失败，请重新启动应用。');
            return;
          }
          this.datafilesNotified = true;
          this.phase = SplashPhase.InitializingEngine;
        }
        if (this.datafilesNotified && engineNapi.isBlenderReady()) {
          this.phase = SplashPhase.Done;
          this.stopPolling();
          return;
        }
      } catch (e) {
        this.failStartup('无法调用原生启动接口，请检查 libentry.so 版本。');
        return;
      }
      // A long first Step can still finish. Only native or resource errors are terminal.
      if (this.pollElapsed >= MAX_WAIT_MS) {
        this.statusText = this.datafilesNotified ? '引擎初始化时间较长，仍在等待窗口就绪。' :
          '资源准备时间较长，仍在等待文件复制完成。';
        if (interval === POLL_INTERVAL_MS) {
          this.stopPolling();
          this.watchStartup(1000);
        }
        return;
      }
      const secs = (this.pollElapsed / 1000).toFixed(1);
      if (this.phase === SplashPhase.CopyingFiles) {
        this.statusText = `正在准备今朝3D资源… (${secs}s)`;
      } else if (this.phase === SplashPhase.InitializingEngine) {
        this.statusText = `今朝3D正在启动… (${secs}s)`;
      }
    }, interval);
  }

  private stopPolling(): void {
    this.pollGeneration++;
    if (this.pollTimer !== -1) {
      clearInterval(this.pollTimer);
      this.pollTimer = -1;
    }
  }

  private failStartup(message: string): void {
    this.phase = SplashPhase.Failed;
    this.statusText = message;
    this.stopPolling();
    hilog.error(DOMAIN, TAG, '%{public}s', message);
  }

  // 根据当前阶段选择图片资源
  private getSplashImage(): Resource {
    if (this.phase === SplashPhase.CopyingFiles) {
      return $r('app.media.splash_phase1');
    }
    return $r('app.media.splash_phase2');
  }

  build() {
    Stack({ alignContent: Alignment.Center }) {
      // 主 XComponent (id 字符串 = "blender_canvas",napi 侧当作 window_id=0)
      XComponent({
        id: 'blender_canvas',
        type: XComponentType.SURFACE,
        libraryname: 'entry',
        controller: this.ctrl
      })
        .width('100%')
        .height('100%')
        .onLoad(() => {
          if (this.lifetime?.active && this.pollTimer === -1) this.startPolling();
          hilog.info(DOMAIN, TAG, 'XComponent onLoad');
        })
        .onDestroy(() => {
          this.stopPolling();
          hilog.info(DOMAIN, TAG, 'XComponent onDestroy');
        })

      // ── 启动图覆盖层 (只在未完成时显示) ──
      if (this.phase !== SplashPhase.Done) {
        Stack({ alignContent: Alignment.BottomStart }) {
          Stack({ alignContent: Alignment.Center }) {
            Column({ space: 16 }) {
              Image(this.getSplashImage())
                .width(112)
                .height(112)
                .objectFit(ImageFit.Contain)
                .borderRadius(24)
              Text('今朝3D')
                .fontSize(24)
                .fontWeight(FontWeight.Medium)
                .fontColor('#FFFFFF')
            }
          }
          .width('100%')
          .height('100%')
          .backgroundColor('#202124')
          Column({ space: 6 }) {
            Row({ space: 8 }) {
              if (this.phase !== SplashPhase.Failed) {
                LoadingProgress()
                .width(20)
                .height(20)
                .color('#FFFFFF')
              }
              Text(this.statusText)
                .fontSize(14)
                .fontColor('#FFFFFF')
            }
          }
          .padding({ left: 24, bottom: 32 })
          .alignItems(HorizontalAlign.Start)
        }
        .width('100%')
        .height('100%')
      }
    }
    .width('100%')
    .height('100%')
    .focusable(true)
    .defaultFocus(true)
    .onBlur(() => {
      engineNapi.releaseWindowInput(0);
    })
    .onKeyEvent((event: KeyEvent) => {
      if (event.type === KeyType.Down || event.type === KeyType.Up) {
        const action = event.type === KeyType.Down ? 1 : 0;
        engineNapi.sendKeyEventW(0, action, event.keyCode, 0);  // 主窗口 id=0
      }
      return true;
    })
  }
}
