// entry/src/main/ets/entryability/EntryAbility.ets

import { AbilityConstant, UIAbility, Want } from '@kit.AbilityKit';
import { hilog } from '@kit.PerformanceAnalysisKit';
import { window } from '@kit.ArkUI';
import fs from '@ohos.file.fs';
import { resourceManager } from '@kit.LocalizationKit';
import SubWindowHost from './SubWindowHost';

const DOMAIN = 0x0000;
const TAG = 'Jinzhao3D_EA';

/**
 * 手动可靠的递归创建目录树
 */
function mkdirsSync(dirPath: string): void {
  const parts = dirPath.split('/');
  let current = '';
  for (let i = 0; i < parts.length; i++) {
    if (parts[i] === '') {
      current += '/';
      continue;
    }
    if (current !== '/' && current !== '') {
      current += '/';
    }
    current += parts[i];
    try {
      fs.statSync(current);
    } catch (e) {
      // statSync 抛异常通常表示不存在，尝试创建
      try {
        fs.mkdirSync(current);
      } catch (err2) {
        // 由于并发或者其它原因创建失败，忽略继续
      }
    }
  }
}

async function copyRawfileDirRecursive(
  rm: resourceManager.ResourceManager,
  rawDir: string,
  destDir: string
): Promise<void> {

  mkdirsSync(destDir);

  let fileList: string[] = [];
  try {
    fileList = await rm.getRawFileList(rawDir);
  } catch (e) {
    hilog.error(DOMAIN, TAG, `getRawFileList failed for: ${rawDir}`);
    throw new Error(rawDir);
  }

  for (const name of fileList) {
    const rawPath = `${rawDir}/${name}`;
    const destPath = `${destDir}/${name}`;

    let isDir = false;
    try {
      const subList = await rm.getRawFileList(rawPath);
      // 有些鸿蒙版本对文件调 getRawFileList 会返回 [] 而不是抛异常
      // 但它如果是文件，后续会按目录递归为空而自然跳过，保险起见都走异常判定
      if (subList && subList.length > 0) {
        isDir = true;
      }
    } catch (_) {
      isDir = false;
    }

    if (isDir) {
      await copyRawfileDirRecursive(rm, rawPath, destPath);
      continue;
    }

    try {
      await copyRawfileFile(rm, rawPath, destPath);
    } catch (e) {
      throw new Error(`copy failed: ${rawPath}`);
    }
  }
}

async function copyRawfileFile(
  rm: resourceManager.ResourceManager,
  rawPath: string,
  destPath: string
): Promise<void> {
  try {
    // 确保文件的父目录一定存在
    const parentDir = destPath.substring(0, destPath.lastIndexOf('/'));
    mkdirsSync(parentDir);

    // 类型断言为 Uint8Array
    const uint8Buf = await rm.getRawFileContent(rawPath) as Uint8Array;

    let file: fs.File | null = null;
    try {
      file = fs.openSync(destPath, fs.OpenMode.CREATE | fs.OpenMode.READ_WRITE | fs.OpenMode.TRUNC);
      // Copy only this view into the concrete ArrayBuffer required by ArkTS.
      const bytes = new ArrayBuffer(uint8Buf.byteLength);
      new Uint8Array(bytes).set(uint8Buf);
      if (bytes.byteLength > 0 && fs.writeSync(file.fd, bytes) !== bytes.byteLength) {
        throw new Error('Incomplete write');
      }
    } finally {
      if (file) {
        try {
          fs.closeSync(file);
        } catch (_) {}
      }
    }
  } catch (e) {
    hilog.error(DOMAIN, TAG, `copyRawfileFile error - path: ${rawPath}, msg: ${e?.message ?? JSON.stringify(e)}`);
    throw new Error(`Failed to copy ${rawPath}`);
  }
}

export default class EntryAbility extends UIAbility {
  static datafilesReady: boolean = false;
  static preparationFailed: boolean = false;
  static filesDir: string = '';
  private static preparing: boolean = false;
  static subWindows: SubWindowHost | undefined = undefined;
  private stageHost: SubWindowHost | undefined = undefined;

  onCreate(want: Want, launchParam: AbilityConstant.LaunchParam): void {}
  onDestroy(): void { this.releaseStage(); }

  onWindowStageCreate(windowStage: window.WindowStage): void {
    // One resource copy per process. Reopening the window must not truncate
    // modules or fonts that may still be in use by Blender.
    if (!EntryAbility.datafilesReady && !EntryAbility.preparing) {
      EntryAbility.preparing = true;
      EntryAbility.filesDir = this.context.filesDir;
      EntryAbility.preparationFailed = false;
      this.prepareRuntimeDatafiles().then(() => {
        EntryAbility.datafilesReady = true;
        EntryAbility.preparing = false;
      }).catch(() => {
        EntryAbility.preparing = false;
        EntryAbility.preparationFailed = true;
        hilog.error(DOMAIN, TAG, 'Cannot prepare runtime');
      });
    }
    EntryAbility.subWindows?.shutdown();
    const host = new SubWindowHost(windowStage);
    this.stageHost = host;
    EntryAbility.subWindows = host;
    windowStage.loadContent('pages/Index', (err) => {
      if (this.stageHost !== host) return;
      if (!err.code) {
        this.setMainTitle(windowStage);
      } else {
        hilog.error(DOMAIN, TAG, 'Cannot load main page');
        this.releaseStage();
      }
    });
  }

  private async setMainTitle(stage: window.WindowStage): Promise<void> {
    try {
      await stage.getMainWindowSync().setWindowTitle('今朝3D');
    } catch (_) {
      // The system still uses the application label if the decoration is unavailable.
      hilog.warn(DOMAIN, TAG, 'Using default window title');
    }
  }

  private releaseStage(): void {
    const host = this.stageHost;
    this.stageHost = undefined;
    if (host === EntryAbility.subWindows) EntryAbility.subWindows = undefined;
    host?.shutdown();
  }

  private async prepareRuntimeDatafiles(): Promise<void> {
    const blenderBase = `${this.context.filesDir}/blender`;
    // 拷 datafiles
    await copyRawfileDirRecursive(
      this.context.resourceManager,
      'blender/datafiles',
      `${blenderBase}/datafiles`
    );
    hilog.info(DOMAIN, TAG, 'datafiles copy complete');
    // 拷 scripts（新增）
    await copyRawfileDirRecursive(
      this.context.resourceManager,
      'blender/scripts',
      `${blenderBase}/scripts`
    );
    hilog.info(DOMAIN, TAG, 'scripts copy complete');
    // 拷 python 标准库
    await copyRawfileDirRecursive(
      this.context.resourceManager,
      'python_home',
      `${this.context.filesDir}/python_home`
    );
    hilog.info(DOMAIN, TAG, 'python_home copy complete');
  }

  onWindowStageDestroy(): void { this.releaseStage(); }
  onForeground(): void {}
  onBackground(): void {}
}
