// entry/src/main/ets/entryability/EntryAbility.ets

import { BusinessError } from '@kit.BasicServicesKit';
import { AbilityConstant, UIAbility, Want } from '@kit.AbilityKit';
import { hilog } from '@kit.PerformanceAnalysisKit';
import { window } from '@kit.ArkUI';
import fs from '@ohos.file.fs';
import { resourceManager } from '@kit.LocalizationKit';
import SubWindowHost from './SubWindowHost';

import buffer from '@ohos.buffer';
import { runtimePaths, validEmpty } from './RuntimePaths0315';

const DOMAIN = 0x0000;
const TAG = 'Jinzhao3D_EA';

class RuntimeFile {
  target: string;
  incoming: string;
  previous: string;
  old: fs.Stat | undefined;
  fresh: fs.Stat | undefined = undefined;
  saved: boolean = false;
  installed: boolean = false;

  constructor(path: string, pending: string, prior: fs.Stat | undefined) {
    this.target = path;
    this.incoming = pending + '.new';
    this.previous = pending + '.old';
    this.old = prior;
  }
}

function requireDir(path: string): bigint {
  try {
    const st = fs.lstatSync(path);
    if (!st.isDirectory() || st.isSymbolicLink()) throw new Error('Not a plain directory');
    return st.ino;
  } catch (error) {
    throw new Error('Invalid runtime directory');
  }
}

function parentDirs(root: string, path: string, create: boolean): void {
  try {
    if (!path.startsWith(root + '/')) throw new Error('Unexpected location');
    const parts = path.substring(root.length + 1).split('/');
    let dir = root;
    for (let i = 0; i < parts.length - 1; ++i) {
      dir += '/' + parts[i];
      if (create && !fs.accessSync(dir)) fs.mkdirSync(dir);
      requireDir(dir);
    }
  } catch (error) {
    throw new Error('Cannot prepare runtime directories');
  }
}

function regular(path: string): fs.Stat | undefined {
  try {
    if (!fs.accessSync(path)) return undefined;
    const info = fs.lstatSync(path);
    if (info.isSymbolicLink() || !info.isFile()) throw new Error('Unexpected entry');
    return info;
  } catch (error) {
    throw new Error('Invalid runtime file');
  }
}

function checkFile(path: string, expected: fs.Stat | undefined): void {
  try {
    const now = regular(path);
    if (!expected && !now) return;
    if (!expected || !now || now.ino !== expected.ino || now.size !== expected.size ||
      now.mtime !== expected.mtime || now.mtimeNs !== expected.mtimeNs) throw new Error('Changed');
  } catch (error) {
    throw new Error('Runtime entry changed before publication');
  }
}

function sameBytes(path: string, raw: Uint8Array, scratch: ArrayBuffer): boolean {
  try {
    const source = fs.openSync(path, fs.OpenMode.READ_ONLY | fs.OpenMode.NOFOLLOW);
    try {
      if (fs.statSync(source.fd).size !== raw.byteLength) return false;
      let offset = 0;
      while (offset < raw.byteLength) {
        const size = Math.min(raw.byteLength - offset, scratch.byteLength);
        const count = fs.readSync(source.fd, scratch, { length: size });
        if (count < 1 || count > size) throw new Error('Incomplete read');
        if (buffer.compare(new Uint8Array(scratch, 0, count), raw.subarray(offset, offset + count)) !== 0) return false;
        offset += count;
      }
      return true;
    } finally {
      fs.closeSync(source);
    }
  } catch (error) {
    throw new Error('Cannot compare runtime file');
  }
}

async function stageFile(file: RuntimeFile, raw: Uint8Array, scratch: ArrayBuffer): Promise<void> {
  try {
    checkFile(file.incoming, undefined);
    const out = fs.openSync(file.incoming, fs.OpenMode.CREATE | fs.OpenMode.WRITE_ONLY | fs.OpenMode.NOFOLLOW);
    try {
      if (raw.byteLength > 0) {
        const bytes = new ArrayBuffer(raw.byteLength);
        new Uint8Array(bytes).set(raw);
        if (await fs.write(out.fd, bytes) !== bytes.byteLength) throw new Error('Short write');
      }
      await fs.fsync(out.fd);
    } finally {
      try {
        file.fresh = fs.statSync(out.fd);
      } finally {
        fs.closeSync(out);
      }
    }
    if (!sameBytes(file.incoming, raw, scratch)) throw new Error('Verification failed');
  } catch (error) {
    throw new Error('Cannot stage runtime file');
  }
}

class RuntimeBatch {
  root: string;
  pending: string = '';
  owner: bigint | undefined = undefined;
  files: RuntimeFile[] = [];

  constructor(root: string) {
    this.root = root;
  }

  async add(target: string, raw: Uint8Array, old: fs.Stat | undefined, scratch: ArrayBuffer): Promise<void> {
    try {
      if (!this.pending) {
        const prefix = this.root + '/.Runtime-';
        const pending = fs.mkdtempSync(prefix + 'XXXXXX');
        if (!pending.startsWith(prefix) || !/^[a-zA-Z0-9_-]{6}$/.test(pending.substring(prefix.length))) {
          throw new Error('Unexpected staging location');
        }
        this.owner = requireDir(pending);
        this.pending = pending;
      }
      if (requireDir(this.pending) !== this.owner) throw new Error('Stage replaced');
      const item = new RuntimeFile(target, this.pending + '/' + this.files.length, old);
      this.files.push(item);
      await stageFile(item, raw, scratch);
    } catch (error) {
      throw new Error('Cannot stage runtime resources');
    }
  }

  publish(): void {
    try {
      if (!this.pending) return;
      if (requireDir(this.pending) !== this.owner) throw new Error('Stage replaced');
      for (const item of this.files) {
        parentDirs(this.root, item.target, false);
        checkFile(item.target, item.old);
        checkFile(item.incoming, item.fresh);
        if (item.old) {
          checkFile(item.previous, undefined);
          fs.renameSync(item.target, item.previous);
          item.saved = true;
        }
        fs.renameSync(item.incoming, item.target);
        item.installed = true;
        checkFile(item.target, item.fresh);
      }
    } catch (error) {
      throw new Error('Runtime publish failed');
    }
  }

  rollback(): void {
    for (let i = this.files.length - 1; i >= 0; --i) {
      const item = this.files[i];
      if (!item.saved && !item.installed) continue;
      try {
        if (requireDir(this.pending) !== this.owner) return;
        parentDirs(this.root, item.target, false);
        if (item.installed) {
          checkFile(item.target, item.fresh);
          checkFile(item.incoming, undefined);
          fs.renameSync(item.target, item.incoming);
          item.installed = false;
        }
        if (item.saved) {
          checkFile(item.previous, item.old);
          checkFile(item.target, undefined);
          fs.renameSync(item.previous, item.target);
          item.saved = false;
        }
      } catch (error) {
        hilog.error(DOMAIN, TAG, 'Rollback incomplete. Retaining staged runtime files');
      }
    }
  }

  finish(complete: boolean): void {
    try {
      if (!this.pending || requireDir(this.pending) !== this.owner) return;
      for (const item of this.files) {
        if (complete && item.saved && item.old) {
          checkFile(item.previous, item.old);
          fs.unlinkSync(item.previous);
        }
        if (!complete && !item.installed && item.fresh) {
          checkFile(item.incoming, item.fresh);
          fs.unlinkSync(item.incoming);
        }
      }
      if (fs.listFileSync(this.pending).length === 0) fs.rmdirSync(this.pending);
    } catch (error) {
      hilog.error(DOMAIN, TAG, 'Retaining staging files after cleanup error');
    }
  }
}

async function prepareFiles(rm: resourceManager.ResourceManager, root: string): Promise<void> {
  const batch = new RuntimeBatch(root);
  const reused = new Map<string, fs.Stat>();
  const scratch = new ArrayBuffer(256 * 1024);
  let complete = false;
  try {
    requireDir(root);
    for (const name of runtimePaths) {
      if (!/^(blender\/(scripts|datafiles)|python_home)\//.test(name)) throw new Error('Unexpected root');
      for (const part of name.split('/')) {
        if (!part || part === '.' || part === '..' || /[\\:\x00-\x1f]/.test(part)) throw new Error('Invalid name');
      }
      const raw = await rm.getRawFileContent(name);
      if (!raw.byteLength && !validEmpty.includes(name)) throw new Error('Unexpected empty file');
      const path = root + '/' + name;
      parentDirs(root, path, true);
      const old = regular(path);
      if (old && old.size === raw.byteLength && sameBytes(path, raw, scratch)) {
        reused.set(path, old);
        continue;
      }
      await batch.add(path, raw, old, scratch);
    }
    // Reused files may have been replaced while awaiting later raw resources.
    // One final lstat per reused path. Never overwrite an entry changed by another writer.
    reused.forEach((before: fs.Stat, path: string): void => {
      const now = fs.lstatSync(path);
      if (!now.isFile() || now.isSymbolicLink() || now.ino !== before.ino || now.size !== before.size ||
        now.mtime !== before.mtime || now.mtimeNs !== before.mtimeNs ||
        now.ctime !== before.ctime || now.ctimeNs !== before.ctimeNs) throw new Error('Reused runtime file changed');
    });
    batch.publish();
    complete = true;
  } catch (error) {
    batch.rollback();
    throw new Error('Runtime preparation failed');
  } finally {
    batch.finish(complete);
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
    try {
      windowStage.loadContent('pages/Index', (err: BusinessError) => {
        if (this.stageHost !== host) return;
        if (!err.code) {
          this.setMainTitle(windowStage);
        } else {
          hilog.error(DOMAIN, TAG, 'Cannot load main page');
          this.releaseStage();
        }
      });
    } catch (error) {
      hilog.error(DOMAIN, TAG, 'Cannot request main page');
      if (this.stageHost === host) this.releaseStage();
    }
  }

  private async setMainTitle(stage: window.WindowStage): Promise<void> {
    try {
      await stage.getMainWindowSync().setWindowTitle('今朝3D');
    } catch (_) {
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
    await prepareFiles(this.context.resourceManager, this.context.filesDir);
  }

  onWindowStageDestroy(): void { this.releaseStage(); }
  onForeground(): void {}
  onBackground(): void {}
}
