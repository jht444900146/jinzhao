import { hilog } from '@kit.PerformanceAnalysisKit';
import engineNapi from 'libentry.so';

const DOMAIN = 0x0000;
const TAG = 'Jinzhao3D_SubWin';

@Entry({ useSharedStorage: true })
@Component
struct SubWindowPage {
  @LocalStorageProp('blenderWindowId') winId: number = -1;
  private ctrl: XComponentController = new XComponentController();

  aboutToAppear(): void {
    hilog.info(DOMAIN, TAG, `SubWindowPage aboutToAppear winId=${this.winId}`);
  }

  build() {
    Stack() {
      XComponent({
        id: `blender_sub_${this.winId}`,
        type: XComponentType.SURFACE,
        libraryname: 'entry',
        controller: this.ctrl,
      })
        .width('100%')
        .height('100%')
        .onLoad(() => {
          hilog.info(DOMAIN, TAG, `sub XComponent onLoad id=${this.winId}`);
        })
        .onDestroy(() => {
          hilog.info(DOMAIN, TAG, `sub XComponent onDestroy id=${this.winId}`);
        })
    }
    .width('100%')
    .height('100%')
    .focusable(true)                                // 让容器能拿键盘焦点
    .defaultFocus(true)                             // 打开子窗口时默认聚焦
    .onBlur(() => {
      if (this.winId > 0) engineNapi.releaseWindowInput(this.winId);
    })
    .onKeyEvent((event: KeyEvent) => {
      if (this.winId <= 0) return false;
      if (event.type === KeyType.Down || event.type === KeyType.Up) {
        const action = event.type === KeyType.Down ? 1 : 0;
        engineNapi.sendKeyEventW(this.winId, action, event.keyCode, 0);
      }
      return true;                                  // 消费掉,不冒泡到系统
    })
  }
}
