// SPDX-License-Identifier: GPL-3.0-or-later
// Export one existing app-owned copy. No implicit scene save, no sibling URI writes.
import { common } from '@kit.AbilityKit';
import { PromptAction } from '@ohos.arkui.UIContext';
import promptAction from '@ohos.promptAction';
import picker from '@ohos.file.picker';
import fs from '@ohos.file.fs';
import fileUri from '@ohos.file.fileuri';
import { BusinessError } from '@kit.BasicServicesKit';
import util from '@ohos.util';

const PAGE_SIZE: number = 4;
const CHUNK: number = 256 * 1024;
const MAX_BUNDLE: number = 256 * 1024 * 1024;
const MAX_MEMBERS: number = 32;
const FAILED: string = '未导出，请检查文件是否有变动及目标位置是否可写';
const PARTIAL: string = '未完成导出，目标位置可能有不完整的文件，请检查后重新另存';

const CONFLICT: string = '目标文件在导出期间发生变化，已停止写入。请检查目标内容并换用新文件名';

// The picker may provide an eventually consistent length until fsync. The observable
// prefix can lag, but should neither shrink nor exceed the writes completed on this fd.
// A second writer ignoring the lock can still race the next write or change bytes in place.
class Destination0316 {
  private observed: number = 0;
  conflict: boolean = false;

  public accepts(stat: fs.Stat, written: number): boolean {
    try {
      const size = stat.size;
      if (stat.isFile() && Number.isSafeInteger(size) && size >= this.observed && size <= written) {
        this.observed = size;
        return true;
      }
    } catch (error) {
      throw new Error('Cannot inspect destination');
    }
    this.conflict = true;
    return false;
  }
}

class Saved0312 {
  name: string;
  stat: fs.Stat;
  recovery: boolean = false;
  stem: string;
  serial: string = '';
  folder: string = '';
  members: Saved0312[] = [];
  crc: number = 0;
  offset: number = 0;

  constructor(name: string, stat: fs.Stat) {
    this.name = name;
    this.stat = stat;
    // Keep this exact, case-sensitive grammar aligned with zz_ohos_modeling._COPY.
    const copy = /^((?:Model|BeforeOpen|Workspace037)_[0-9]{8}_[0-9]{6})(?:_([0-9]{3,}))?\.blend$/.exec(name);
    this.stem = copy ? copy[1] : name;
    if (copy) {
      this.recovery = this.stem.startsWith('BeforeOpen_');
      // Zero and no suffix compare equally. Never coerce a long serial to Number.
      this.serial = (copy[2] || '').replace(/^0+/, '');
    }
  }
}

function allowedName(name: string): boolean {
  return name.length <= 255 && name === name.trim() && !name.startsWith('.') &&
    !/[\\/:*?"<>|\x00-\x1f\x7f]/.test(name) && /\.(blend|png|exr)$/i.test(name);
}

function matches(a: fs.Stat, b: fs.Stat): boolean {
  try {
    return a.isFile() && !a.isSymbolicLink() && a.ino === b.ino && a.size === b.size &&
      a.mtime === b.mtime && a.ctime === b.ctime && a.mtimeNs === b.mtimeNs && a.ctimeNs === b.ctimeNs;
  } catch (error) {
    return false;
  }
}

// Preserve large sequential reads. Only top up a positive first read shorter than the header.
async function first0315(fd: number, block: ArrayBuffer, minimum: number): Promise<number> {
  try {
    let total = await fs.read(fd, block);
    if (total < 1 || total > block.byteLength) throw new Error('Invalid first read');
    if (total >= minimum) return total;
    const data = new Uint8Array(block);
    while (total < minimum) {
      const rest = new ArrayBuffer(minimum - total);
      const count = await fs.read(fd, rest);
      if (count < 1 || count > rest.byteLength) throw new Error('Incomplete header');
      data.set(new Uint8Array(rest, 0, count), total);
      total += count;
    }
    return total;
  } catch (error) {
    throw new Error('Cannot read file header');
  }
}

function exrHeaderOK(buffer: ArrayBuffer): boolean {
  const header = new DataView(buffer);
  const version = header.getUint32(4, true);
  // Single-part scanline EXR v2. Only LONG_NAMES (0x400) is optional.
  return header.getUint32(0, true) === 20000630 && (version === 2 || version === 0x402);
}

function headerOK(buffer: ArrayBuffer, png: boolean): boolean {
  const b = new Uint8Array(buffer);
  if (png) {
    return b[0] === 137 && b[1] === 80 && b[2] === 78 && b[3] === 71 &&
      b[4] === 13 && b[5] === 10 && b[6] === 26 && b[7] === 10;
  }
  // Blender accepts plain, gzip and zstd .blend files.
  return (b[0] === 66 && b[1] === 76 && b[2] === 69 && b[3] === 78 &&
    b[4] === 68 && b[5] === 69 && b[6] === 82) ||
    (b[0] === 31 && b[1] === 139) ||
    (b[0] === 40 && b[1] === 181 && b[2] === 47 && b[3] === 253);
}

// Structural end checks before granting a destination. Reuse the first read;
// a probe outside it seeks only the app-owned file and restores the copy cursor.
async function renderRange(fd: number, prefix: ArrayBuffer, count: number,
  offset: number, length: number): Promise<DataView> {
  if (offset + length <= count) return new DataView(prefix, offset, length);
  try {
    if (fs.lseek(fd, offset, fs.WhenceType.SEEK_SET) !== offset) throw new Error('Cannot seek source');
    const data = new ArrayBuffer(length);
    const bytes = new Uint8Array(data);
    let used = await fs.read(fd, data);
    if (used <= 0 || used > length) throw new Error('Invalid probe read');
    const scratch = new ArrayBuffer(Math.min(16384, length - used));
    while (used < length) {
      const limit = Math.min(scratch.byteLength, length - used);
      const n = await fs.read(fd, scratch, { length: limit });
      if (n <= 0 || n > limit) throw new Error('Incomplete image');
      bytes.set(new Uint8Array(scratch, 0, n), used);
      used += n;
    }
    if (fs.lseek(fd, count, fs.WhenceType.SEEK_SET) !== count) throw new Error('Cannot restore source');
    return new DataView(data);
  } catch (error) {
    throw new Error('Cannot verify image copy');
  }
}

class ExrLayout {
  private cursor: number = 8;
  private y: number = 0;
  private height: number = 0;
  private rows: number = 0;
  private x: number = 0;
  private width: number = 0;
  private codec: number = 0;
  private stride: number = 0;
  private extra: Float64Array = new Float64Array(0);

  // Sum the uncompressed byte count per scanline. Unit-sampled files need one
  // number. Group any other vertical sample steps before accumulating rows.
  private layout(channels: DataView): boolean {
    const names = new Set<string>();
    const sampled = new Map<number, number>();
    let p = 0;
    while (p < channels.byteLength - 1) {
      let name = '';
      while (p < channels.byteLength && channels.getUint8(p) !== 0) {
        if (name.length >= 255) return false;
        name += String.fromCharCode(channels.getUint8(p++));
      }
      if (!name || names.has(name) || p + 17 >= channels.byteLength) return false;
      names.add(name);
      p++;
      const type = channels.getInt32(p, true);
      const sx = channels.getInt32(p + 8, true);
      const sy = channels.getInt32(p + 12, true);
      if (type < 0 || type > 2 || sx < 1 || sy < 1) return false;
      const columns = Math.floor((this.x + this.width - 1) / sx) - Math.ceil(this.x / sx) + 1;
      const bytes = columns * (type === 1 ? 2 : 4);
      if (sy === 1) this.stride += bytes;
      else sampled.set(sy, (sampled.get(sy) ?? 0) + bytes);
      p += 16;
    }
    if (p !== channels.byteLength - 1 || channels.getUint8(p) !== 0 || !names.size) return false;
    if (sampled.size > 0) {
      this.extra = new Float64Array(this.height);
      sampled.forEach((bytes: number, step: number): void => {
        const first = Math.ceil(this.y / step) * step - this.y;
        for (let i = first; i < this.height; i += step) this.extra[i] += bytes;
      });
    }
    return this.stride > 0 || this.extra.length > 0;
  }

  private name(view: DataView): string {
    let text = '';
    while (this.cursor < view.byteLength && text.length <= 255) {
      const value = view.getUint8(this.cursor++);
      if (value === 0) return text;
      text += String.fromCharCode(value);
    }
    throw new Error('Incomplete EXR attribute');
  }

  // OpenEXR Header::sanityCheck applies the same signed bound to both windows.
  // Display and data windows can have different origins, extents and overlap.
  private validWindow(view: DataView): boolean {
    const limit = 0x3fffffff;
    const x0 = view.getInt32(this.cursor, true);
    const y0 = view.getInt32(this.cursor + 4, true);
    const x1 = view.getInt32(this.cursor + 8, true);
    const y1 = view.getInt32(this.cursor + 12, true);
    return x0 > -limit && y0 > -limit && x0 <= x1 && y0 <= y1 && x1 < limit && y1 < limit;
  }

  private async header(fd: number, prefix: ArrayBuffer, count: number, size: number): Promise<boolean> {
    let base = 0;
    let view = await renderRange(fd, prefix, count, 0, Math.min(CHUNK, size));
    let refills = 0;
    const lines: number[] = [1, 1, 1, 16, 32, 16, 32, 32, 32, 256];
    let channels: DataView | undefined = undefined;
    let display = false;
    let lineOrder = false;
    // Skip optional metadata by declared size. Keep the next name/type pair,
    // length and Blender's required attribute data (<=4096 bytes) in one window.
    while (base + this.cursor < size) {
      if (base + view.byteLength < size && this.cursor + 4612 > view.byteLength) {
        if (++refills > 16) return false;
        base += this.cursor;
        this.cursor = 0;
        view = await renderRange(fd, prefix, count, base, Math.min(CHUNK, size - base));
      }
      const key = this.name(view);
      if (!key) {
        this.cursor += base;
        return channels !== undefined && display && lineOrder && this.height > 0 &&
          this.rows > 0 && this.layout(channels);
      }
      const type = this.name(view);
      const length = view.getUint32(this.cursor, true);
      this.cursor += 4;
      if (!type || length > size - base - this.cursor) return false;
      if (key === 'dataWindow') {
        if (this.height !== 0 || type !== 'box2i' || length !== 16 || !this.validWindow(view)) return false;
        this.x = view.getInt32(this.cursor, true);
        this.width = view.getInt32(this.cursor + 8, true) - this.x + 1;
        this.y = view.getInt32(this.cursor + 4, true);
        this.height = view.getInt32(this.cursor + 12, true) - this.y + 1;
        if (this.width < 1 || this.width > 65536 || this.height < 1 || this.height > 65536) return false;
      } else if (key === 'compression') {
        if (this.rows !== 0 || type !== 'compression' || length !== 1) return false;
        const codec = view.getUint8(this.cursor);
        if (codec >= lines.length) return false;
        this.codec = codec;
        this.rows = lines[codec];
      } else if (key === 'displayWindow') {
        if (display || type !== 'box2i' || length !== 16 || !this.validWindow(view)) return false;
        display = true;
      } else if (key === 'lineOrder') {
        if (lineOrder || type !== 'lineOrder' || length !== 1 || view.getUint8(this.cursor) > 1) return false;
        lineOrder = true;
      } else if (key === 'channels') {
        if (channels || type !== 'chlist' || length < 19 ||
          view.getUint8(this.cursor + length - 1) !== 0) return false;
        channels = new DataView(view.buffer, view.byteOffset + this.cursor, length);
      }
      this.cursor += length;
    }
    return false;
  }

  async verify(fd: number, prefix: ArrayBuffer, count: number, size: number,
    active: () => boolean): Promise<boolean> {
    if (!(await this.header(fd, prefix, count, size))) return false;
    const blocks = Math.ceil(this.height / this.rows);
    const start = this.cursor + blocks * 8;
    if (start + blocks * 9 > size || !active()) return false;
    const table = await renderRange(fd, prefix, count, this.cursor, blocks * 8);
    // Sparse large chunks need only their headers. Batch closely spaced row
    // headers (especially ZIPS and uncompressed exports) into one read window.
    const windowSize = size - start >= blocks * 16384 ? 8 : 65536;
    const window = new ArrayBuffer(windowSize);
    const bytes = new Uint8Array(window);
    const scratch = new ArrayBuffer(8);
    const probe = new DataView(window);
    const initial = new DataView(prefix, 0, count);
    let base = 0;
    let available = count;
    let position = start;
    // Walk physical bytes. Each row index must point back to the exact current
    // offset. With positive lengths and exactly 'blocks' iterations this also
    // proves that every indexed block occurs once, in any physical order.
    try {
      for (let k = 0; k < blocks; k++) {
        if (position > size - 9 || !active()) return false;
        if (position + 8 > base + available) {
          if (fs.lseek(fd, position, fs.WhenceType.SEEK_SET) !== position) return false;
          base = position;
          const limit = Math.min(windowSize, size - position);
          available = await fs.read(fd, window, { length: limit });
          if (!Number.isSafeInteger(available) || available <= 0 || available > limit) return false;
          while (available < 8) {
            const n = await fs.read(fd, scratch, { length: 8 - available });
            if (!Number.isSafeInteger(n) || n <= 0 || n > 8 - available) return false;
            bytes.set(new Uint8Array(scratch, 0, n), available);
            available += n;
          }
        }
        const source = base === 0 ? initial : probe;
        const row = source.getInt32(position - base, true) - this.y;
        if (row < 0 || row >= this.height || row % this.rows !== 0) return false;
        const slot = (row / this.rows) * 8;
        const offset = table.getUint32(slot, true) + table.getUint32(slot + 4, true) * 4294967296;
        if (!Number.isSafeInteger(offset) || offset !== position) return false;
        const lines = Math.min(this.rows, this.height - row);
        let raw = this.stride * lines;
        if (this.extra.length > 0) {
          for (let j = row; j < row + lines; j++) raw += this.extra[j];
        }
        const length = source.getUint32(position - base + 4, true);
        // Compressed EXR may store a raw block when compression would not help.
        if (length === 0 || length > size - position - 8 || length > raw ||
          (this.codec === 0 && length !== raw)) return false;
        position += 8 + length;
      }
      if (base !== 0 && fs.lseek(fd, count, fs.WhenceType.SEEK_SET) !== count) return false;
      return position === size;
    } catch (error) {
      return false;
    }
  }
}

// Preflight PNG chunks on the already opened source. The eight-byte signature was
// checked by headerOK. Keep a constant amount of scratch space, even for large IDATs.
class PngGuard047 {
  private table: Uint32Array = crcTable();
  private field: DataView = new DataView(new ArrayBuffer(8));
  private used: number = 0;
  private next: number = 8;
  private kind: number = 0;
  private left: number = 0;
  private crc: number = 0;
  private palette: boolean = false;
  private image: boolean = false;
  private nonempty: boolean = false;
  private afterImage: boolean = false;
  private ended: boolean = false;

  private begin(size: number): boolean {
    const length = this.field.getUint32(0);
    const kind = this.field.getUint32(4);
    if (length > 0x7fffffff || length > size - this.next - 12) return false;
    const first = this.next === 8;
    if (first !== (kind === 0x49484452)) return false; // One initial IHDR.
    if (first && length !== 13) return false;
    this.next += length + 12;
    if (kind === 0x504c5445) { // PLTE
      if (this.palette || this.image || length === 0 || length > 768 || length % 3 !== 0) return false;
      this.palette = true;
    }
    if (kind === 0x49444154) { // IDAT
      if (this.afterImage) return false;
      this.image = true;
      if (length > 0) this.nonempty = true;
    } else if (this.image) {
      this.afterImage = true;
    }
    if (kind === 0x49454e44 && (length !== 0 || !this.nonempty || this.next !== size)) return false;
    let crc = 0xffffffff;
    for (let j = 4; j < 8; j++) {
      const b = this.field.getUint8(j);
      if (!(b >= 65 && b <= 90) && !(b >= 97 && b <= 122)) return false;
      crc = (crc >>> 8) ^ this.table[(crc ^ b) & 255];
    }
    this.crc = crc;
    this.kind = kind;
    this.left = length;
    this.used = 0;
    return true;
  }

  private feed(bytes: Uint8Array, start: number, end: number, size: number): boolean {
    let i = start;
    while (i < end) {
      if (this.ended) return false;
      if (this.kind === 0) {
        while (this.used < 8 && i < end) this.field.setUint8(this.used++, bytes[i++]);
        if (this.used < 8) return true;
        if (!this.begin(size)) return false;
      }
      const count = Math.min(this.left, end - i);
      if (this.kind === 0x49484452 && this.left > 5) {
        // Keep only the dimensions, using the now free header buffer.
        const base = 13 - this.left;
        for (let j = 0; j < Math.min(count, 8 - base); j++) this.field.setUint8(base + j, bytes[i + j]);
        if (base + count >= 8) {
          const width = this.field.getUint32(0);
          const height = this.field.getUint32(4);
          if (width === 0 || height === 0 || width > 0x7fffffff || height > 0x7fffffff) return false;
        }
      }
      let crc = this.crc;
      const table = this.table;
      const stop = i + count;
      for (; i < stop; i++) crc = (crc >>> 8) ^ table[(crc ^ bytes[i]) & 255];
      this.crc = crc;
      this.left -= count;
      if (this.left > 0) return true;
      while (this.used < 4 && i < end) this.field.setUint8(this.used++, bytes[i++]);
      if (this.used < 4) return true;
      if (((crc ^ 0xffffffff) >>> 0) !== this.field.getUint32(0)) return false;
      this.ended = this.kind === 0x49454e44;
      this.kind = 0;
      this.used = 0;
    }
    return true;
  }

  async verify(fd: number, prefix: ArrayBuffer, count: number, size: number,
    active: () => boolean): Promise<boolean> {
    if (size < 58 || count < 12 || count > size || !this.feed(new Uint8Array(prefix), 8, count, size)) return false;
    try {
      if (count < size) {
        const block = new ArrayBuffer(Math.min(CHUNK, size - count));
        const bytes = new Uint8Array(block);
        let total = count;
        while (total < size) {
          if (!active()) return false;
          const limit = Math.min(block.byteLength, size - total);
          const n = await fs.read(fd, block, { length: limit });
          if (!Number.isSafeInteger(n) || n <= 0 || n > limit || !this.feed(bytes, 0, n, size)) return false;
          total += n;
        }
        // Preserve the original prefix and the copy loop's expected read cursor.
        if (fs.lseek(fd, count, fs.WhenceType.SEEK_SET) !== count) return false;
      }
    } catch (error) {
      return false;
    }
    return this.ended && this.next === size;
  }
}

async function renderBoundary(fd: number, prefix: ArrayBuffer, count: number,
  size: number, png: boolean, active: () => boolean): Promise<boolean> {
  try {
    if (!png) return await new ExrLayout().verify(fd, prefix, count, size, active);
    return await new PngGuard047().verify(fd, prefix, count, size, active);
  } catch (error) {
    return false;
  }
}


// The system file picker normally provisions an empty file. Use its exact URI,
// never CREATE, TRUNC or unlink. Some providers permit write-only grants.
async function openGranted(uri: string, active: () => boolean): Promise<fs.File> {
  try {
    return await fs.open(uri, fs.OpenMode.READ_WRITE);
  } catch (error) {
    const code = (error as BusinessError).code;
    if (!active() || (code !== 13900001 && code !== 13900012 && code !== 13900020)) {
      throw new Error('Cannot open picker grant');
    }
    try {
      return await fs.open(uri, fs.OpenMode.WRITE_ONLY);
    } catch (writeError) {
      throw new Error('Cannot open write-only grant');
    }
  }
}

const LOCKED: string = '目标文件被占用或不支持文件锁，请换用本机目录和新文件名';
const NOT_OPEN: string = '无法打开系统授权的目标文件，请在可写的本机目录下另存新文件';
const FOLDER_FAIL: string = '无法新建文件夹，请选择可写的本机目录并使用新名称';
const FOLDER_EXISTS: string = '同名文件或文件夹已存在，请换一个新名称';
const FOLDER_BAD: string = '请使用 1 至 64 个字符的文件夹名，不能含路径、首尾空格或特殊符号';
const COPY_GONE: string = '没有找到本次保存的工程副本，请重新保存';
const CANCEL_FOLDER: string = '已创建文件夹，未导出工程。应用内副本已保留';

function folderNameOK(name: string): boolean {
  if (!safeMember(name) || name.length > 64 || name.endsWith('.') ||
      /[%\u0080-\u009f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]/.test(name) ||
      /^(con|prn|aux|nul|com[1-9]|lpt[1-9])$/i.test(name)) return false;
  try {
    return encodeURIComponent(name).length > 0;
  } catch (error) {
    return false;
  }
}

// Accept a local document grant only. Never turn a file grant into a grant for
// its parent. Decode one segment at a time and require agreement with FileUri.
function localDocumentPath(uri: string): string {
  if (!uri.startsWith('file://docs/storage/') || /[?#]/.test(uri)) return '';
  try {
    const item = new fileUri.FileUri(uri);
    if (item.isRemoteUri()) return '';
    const parts = uri.substring('file://docs/'.length).split('/');
    let path = '';
    for (const part of parts) {
      const name = decodeURIComponent(part);
      if (!name || name === '.' || name === '..' || /[\\/\x00-\x1f\x7f]/.test(name)) return '';
      path += '/' + name;
    }
    return path === item.path ? path : '';
  } catch (error) {
    return '';
  }
}

class NewFolder {
  path: string = '';
  uri: string = '';
  created: boolean = false;
  private inode: bigint = BigInt(0);

  async create(context: common.UIAbilityContext, name: string, active: () => boolean): Promise<string> {
    if (!folderNameOK(name)) return FOLDER_BAD;
    if (!canIUse('SystemCapability.FileManagement.UserFileService.FolderSelection')) {
      return '本设备不支持文件夹授权，请直接使用系统另存';
    }
    try {
      const pick = new picker.DocumentSelectOptions();
      pick.selectMode = picker.DocumentSelectMode.FOLDER;
      pick.maxSelectNumber = 1;
      const parents = await new picker.DocumentViewPicker(context).select(pick);
      if (!active() || parents.length === 0) return '';
      if (parents.length !== 1) return FOLDER_FAIL;
      const parentUri = parents[0].replace(/\/$/, '');
      const parent = localDocumentPath(parentUri);
      if (!parent) return FOLDER_FAIL;
      const childUri = parentUri + '/' + encodeURIComponent(name);
      const child = localDocumentPath(childUri);
      if (!child || child !== parent + '/' + name) return FOLDER_FAIL;
      const before = await fs.lstat(parent);
      if (!before.isDirectory() || before.isSymbolicLink()) return FOLDER_FAIL;
      if (await fs.access(child)) return FOLDER_EXISTS;
      if (!active()) return '';
      // Non-recursive mkdir fails on a collision. Never reuse a previous folder.
      try {
        await fs.mkdir(child);
      } catch (error) {
        return (error as BusinessError).code === 13900015 ? FOLDER_EXISTS : FOLDER_FAIL;
      }
      this.created = true;
      const after = await fs.lstat(parent);
      const fresh = await fs.lstat(child);
      if (!after.isDirectory() || after.isSymbolicLink() || after.ino !== before.ino ||
          !fresh.isDirectory() || fresh.isSymbolicLink()) return FOLDER_FAIL;
      this.inode = fresh.ino;
      this.path = child;
      this.uri = childUri;
      return '';
    } catch (error) {
      return FOLDER_FAIL;
    }
  }

  async contains(grant: string): Promise<boolean> {
    try {
      const path = localDocumentPath(grant.split('?')[0].split('#')[0]);
      if (!path || path.substring(0, path.lastIndexOf('/')) !== this.path) return false;
      const folder = await fs.lstat(this.path);
      return folder.isDirectory() && !folder.isSymbolicLink() && folder.ino === this.inode;
    } catch (error) {
      return false;
    }
  }
}

function destinationOK(uri: string, extension: string): boolean {
  if (!uri.startsWith('file://')) return false;
  const path = uri.split('?')[0].split('#')[0];
  const pieces = path.substring(7).split('/');
  if (pieces.length < 2) return false;
  for (const part of pieces) {
    const decoded = decodeURIComponent(part);
    if (decoded === '.' || decoded === '..' || /[\\/\x00-\x1f\x7f]/.test(decoded)) return false;
  }
  const name = decodeURIComponent(pieces[pieces.length - 1]);
  const model = extension === '.zip' || extension === '.stl';
  return (model ? safeMember(name) : allowedName(name)) && name.toLowerCase().endsWith(extension);
}

function safeMember(name: string): boolean {
  return name.length <= 255 && name.trim() === name && !name.startsWith('.') &&
    !/[\\/:*?"<>|\x00-\x1f\x7f]/.test(name) && !/^(con|prn|aux|nul|com[1-9]|lpt[1-9])\./i.test(name);
}

function sameDirectory(a: fs.Stat, b: fs.Stat): boolean {
  try {
    return a.isDirectory() && !a.isSymbolicLink() && a.ino === b.ino &&
      a.ctimeNs === b.ctimeNs && a.mtimeNs === b.mtimeNs && a.ctime === b.ctime && a.mtime === b.mtime;
  } catch (error) {
    return false;
  }
}

async function collectExport(base: string, name: string, rows: Saved0312[]): Promise<void> {
  try {
    if (!/^Export-[a-z0-9_-]{8}$/.test(name)) return;
    const path = base + '/' + name;
    const stat = await fs.lstat(path);
    if (!stat.isDirectory() || stat.isSymbolicLink()) return;
    const files = await fs.listFile(path);
    if (files.length === 0 || files.length > MAX_MEMBERS) return;
    const stl = files.length === 1 && files[0] === 'source.stl';
    if (!stl && (!files.includes('source.obj') || !files.includes('source.mtl'))) return;
    const row = new Saved0312(name + (stl ? '.stl' : '-OBJ.zip'), stat);
    row.folder = name;
    const seen: string[] = [];
    let total: number = 0;
    for (const file of files.sort()) {
      if (!safeMember(file) || seen.includes(file.toLowerCase())) return;
      if (!stl && file !== 'source.obj' && file !== 'source.mtl' && !/\.(png|jpe?g)$/i.test(file)) return;
      seen.push(file.toLowerCase());
      const item = await fs.lstat(path + '/' + file);
      if (!item.isFile() || item.isSymbolicLink() || !Number.isSafeInteger(item.size) || item.size < 4) return;
      if (file === 'source.mtl' && item.size > CHUNK) return;
      total += item.size;
      if (total > MAX_BUNDLE) return;
      row.members.push(new Saved0312(file, item));
    }
    if (sameDirectory(await fs.lstat(path), stat)) rows.push(row);
  } catch (error) {
    return;
  }
}

async function verifyFolder(base: string, row: Saved0312): Promise<void> {
  try {
    const parent = await fs.lstat(base);
    const path = base + '/' + row.folder;
    if (!parent.isDirectory() || parent.isSymbolicLink() ||
        !sameDirectory(await fs.lstat(path), row.stat)) throw new Error('Folder changed');
    const names = await fs.listFile(path);
    if (names.length !== row.members.length) throw new Error('Member count changed');
    for (const item of row.members) {
      if (!names.includes(item.name) || !matches(await fs.lstat(path + '/' + item.name), item.stat)) {
        throw new Error('Export changed');
      }
    }
  } catch (error) {
    throw new Error('Export not available');
  }
}

// ZIP32 STORE. Preflight computes sizes and CRCs, so no seek or temporary archive is needed.
function crcTable(): Uint32Array {
  const table = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    let c = i;
    for (let j = 0; j < 8; j++) c = (c >>> 1) ^ ((c & 1) === 1 ? 0xedb88320 : 0);
    table[i] = c;
  }
  return table;
}

function entryHeader(item: Saved0312, central: boolean): ArrayBuffer {
  try {
    const name = util.TextEncoder.create('utf-8').encodeInto(item.name);
    if (name.length > 255) throw new Error('Filename too long');
    const start = central ? 46 : 30;
    const buffer = new ArrayBuffer(start + name.length);
    const view = new DataView(buffer);
    view.setUint32(0, central ? 0x02014b50 : 0x04034b50, true);
    const shift = central ? 2 : 0;
    if (central) {
      view.setUint16(4, 20, true);
      view.setUint32(42, item.offset, true);
    }
    view.setUint16(4 + shift, 20, true);
    view.setUint16(6 + shift, 0x800, true);
    view.setUint16(12 + shift, 33, true);
    view.setUint32(14 + shift, item.crc, true);
    view.setUint32(18 + shift, item.stat.size, true);
    view.setUint32(22 + shift, item.stat.size, true);
    view.setUint16(26 + shift, name.length, true);
    new Uint8Array(buffer, start).set(name);
    return buffer;
  } catch (error) {
    throw new Error('Cannot encode filename');
  }
}

function zipEnd(count: number, start: number, size: number): ArrayBuffer {
  const buffer = new ArrayBuffer(22);
  const view = new DataView(buffer);
  view.setUint32(0, 0x06054b50, true);
  view.setUint16(8, count, true);
  view.setUint16(10, count, true);
  view.setUint32(12, size, true);
  view.setUint32(16, start, true);
  return buffer;
}

// Track JPEG marker boundaries only. APP/EXIF may contain a complete thumbnail.
class JpegBoundary0316 {
  private skip: number = 0;
  private segment: number = 0;
  private high: number = -1;
  private prefix: boolean = false;
  private entropy: boolean = false;
  private frame: boolean = false;
  private scan: boolean = false;
  complete: boolean = false;

  // SOI has already been checked. Only retain scalar state between reads.
  feed(part: Uint8Array): void {
    let i = 0;
    while (i < part.length && !this.complete) {
      if (this.skip > 0) {
        const n = Math.min(this.skip, part.length - i);
        this.skip -= n;
        i += n;
        continue;
      }
      if (this.segment !== 0) {
        if (this.high < 0) {
          this.high = part[i++];
          continue;
        }
        const n = this.high * 256 + part[i++];
        if (n < 2) throw new Error('Invalid JPEG segment');
        this.skip = n - 2;
        if (this.segment === 0xda) {
          if (!this.frame || n < 8) throw new Error('Invalid JPEG scan');
          this.scan = true;
          this.entropy = true;
        }
        this.high = -1;
        this.segment = 0;
        continue;
      }
      if (!this.prefix) {
        if (this.entropy) {
          i = part.indexOf(0xff, i);
          if (i < 0) return;
        }
        if (part[i++] !== 0xff) throw new Error('Missing JPEG marker');
        this.prefix = true;
        continue;
      }
      const code = part[i++];
      if (code === 0xff) continue;
      this.prefix = false;
      if (code === 0x01 || (this.entropy && (code === 0 || (code >= 0xd0 && code <= 0xd7)))) continue;
      if (code === 0xd9 && this.scan) {
        this.complete = true;
        return;
      }
      if (code < 0xc0 || (code >= 0xd0 && code <= 0xd9)) throw new Error('Invalid JPEG marker');
      if (code <= 0xcf && code !== 0xc4 && code !== 0xc8 && code !== 0xcc) this.frame = true;
      if (code !== 0xdc) this.entropy = false;
      this.segment = code;
    }
  }
}

class Bundle0312 {
  private row: Saved0312;
  private base: string;
  private active: () => boolean;
  private table: Uint32Array = crcTable();
  private written: number = 0;
  private destination: Destination0316 = new Destination0316();
  private maps: string[] = [];
  private libraries: number = 0;
  private faces: boolean = false;

  constructor(base: string, row: Saved0312, active: () => boolean) {
    this.base = base;
    this.row = row;
    this.active = active;
  }

  private async write(fd: number, data: ArrayBuffer, length: number): Promise<void> {
    if (!this.active()) throw new Error('Inactive');
    try {
      // Even the first STL block can follow asynchronous source reads.
      if (!this.destination.accepts(await fs.stat(fd), this.written)) throw new Error('Destination size conflict');
      if (!this.active()) throw new Error('Inactive');
      this.written += length;
      if (await fs.write(fd, data, { length: length }) !== length) throw new Error('Short write');
    } catch (error) {
      throw new Error('Destination write failed');
    }
  }

  private inspectLine(line: string, obj: boolean): void {
    const text = line.trim();
    if (text.length === 0 || text.startsWith('#')) return;
    if (obj) {
      if (/^mtllib(\s|$)/i.test(text)) {
        if (!/^mtllib\s+source\.mtl$/.test(text)) throw new Error('Nonlocal MTL');
        this.libraries++;
      }
      if (text.startsWith('f ')) this.faces = true;
    } else if (/^(map_\S*|bump|disp|refl|norm|decal)(\s|$)/i.test(text)) {
      let file = text.replace(/^\S+\s*/, '');
      if (/^(map_bump|bump)\s/i.test(text) && file.startsWith('-bm')) {
        const args = /^-bm[ \t]+([^ \t]{1,48})[ \t]+(.+)$/.exec(file);
        if (!args || !/^\+?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$/.test(args[1])) {
          throw new Error('Invalid bump multiplier');
        }
        const strength = Number(args[1]);
        if (strength > 3.4028234663852886e38 ||
          (strength < 1.401298464324817e-45 && /[1-9]/.test(args[1].toLowerCase().split('e')[0]))) {
          throw new Error('Bump multiplier outside float range');
        }
        file = args[2];
      }
      if (/^[-']/.test(file) || !safeMember(file) || !/\.(png|jpe?g)$/i.test(file)) throw new Error('Nonlocal map');
      if (!this.maps.includes(file)) {
        this.maps.push(file);
        if (this.maps.length > MAX_MEMBERS - 2) throw new Error('Too many maps');
      }
    }
  }

  private async transfer(item: Saved0312, fd: number): Promise<void> {
    try {
      const path = this.base + '/' + this.row.folder + '/' + item.name;
      const source = await fs.open(path, fs.OpenMode.READ_ONLY | fs.OpenMode.NOFOLLOW);
      try {
        if (!matches(await fs.stat(source.fd), item.stat)) throw new Error('Stale file');
        // Bound synchronous text decoding and line inspection per UI turn.
        const textInput = fd < 0 && (item.name === 'source.obj' || item.name === 'source.mtl');
        const block = new ArrayBuffer(textInput ? 64 * 1024 : CHUNK);
        const bytes = new Uint8Array(block);
        const decoder = util.TextDecoder.create('utf-8', { fatal: true });
        const obj = item.name === 'source.obj';
        // Check image boundaries during preflight, before requesting the destination.
        const png = fd < 0 && /\.png$/i.test(item.name);
        const jpeg = fd < 0 && /\.jpe?g$/i.test(item.name);
        const pngEnd: number[] = [0, 0, 0, 0, 73, 69, 78, 68, 174, 66, 96, 130];
        const boundary = new JpegBoundary0316();
        let tail: string = '';
        let size: number = 0;
        let crc: number = 0xffffffff;
        while (size < item.stat.size) {
          if (!this.active()) throw new Error('Inactive');
          const minimum = item.name === 'source.stl' ? 84 : (png ? 33 : 3);
          const count = fd < 0 && size === 0 ? await first0315(source.fd, block, minimum) :
            await fs.read(source.fd, block);
          if (!this.active()) throw new Error('Inactive');
          if (count <= 0 || count > block.byteLength || count > item.stat.size - size) throw new Error('Source size changed');
          if (fd < 0 && size === 0) {
            if (item.name === 'source.stl') {
              if (count < 84 || item.stat.size <= 84 ||
                  84 + new DataView(block).getUint32(80, true) * 50 !== item.stat.size) throw new Error('Invalid STL');
            } else if (png) {
              const head = new DataView(block);
              if (item.stat.size < 58 || count < 33 || !headerOK(block, true) ||
                head.getUint32(8) !== 13 || head.getUint32(12) !== 0x49484452 ||
                head.getUint32(16) === 0 || head.getUint32(20) === 0) throw new Error('Invalid PNG');
            } else if (jpeg) {
              if (count < 3 || bytes[0] !== 255 || bytes[1] !== 216 || bytes[2] !== 255) throw new Error('Invalid JPEG');
            }
          }
          if (png) {
            const end = item.stat.size - pngEnd.length;
            for (let i = Math.max(0, end - size); i < count; i++) {
              if (bytes[i] !== pngEnd[size + i - end]) throw new Error('Incomplete PNG');
            }
          } else if (jpeg && !boundary.complete) {
            boundary.feed(bytes.subarray(size === 0 ? 2 : 0, count));
            if (size + count === item.stat.size && !boundary.complete) throw new Error('Incomplete JPEG');
          }
          size += count;
          if (fd < 0 && (obj || item.name === 'source.mtl')) {
            const more = size < item.stat.size;
            const text = tail + decoder.decodeToString(bytes.subarray(0, count), { stream: more });
            if (text.includes('\x00')) throw new Error('Binary text');
            const lines = text.split('\n');
            tail = more ? lines[lines.length - 1] : '';
            if (tail.length > CHUNK) throw new Error('Oversize line');
            for (let i = 0; i < lines.length - (more ? 1 : 0); i++) this.inspectLine(lines[i], obj);
          }
          for (let i = 0; i < count; i++) crc = (crc >>> 8) ^ this.table[(crc ^ bytes[i]) & 255];
          if (fd >= 0) await this.write(fd, block, count);
        }
        crc = (crc ^ 0xffffffff) >>> 0;
        if (fd < 0) item.crc = crc;
        if (item.crc !== crc || !matches(await fs.stat(source.fd), item.stat) ||
            !matches(await fs.lstat(path), item.stat)) throw new Error('File changed during copy');
      } finally {
        await fs.close(source);
      }
    } catch (error) {
      throw new Error('Could not read or copy export');
    }
  }

  public async save(context: common.UIAbilityContext): Promise<string> {
    const zip = this.row.name.endsWith('.zip');
    try {
      await verifyFolder(this.base, this.row);
      for (const item of this.row.members) await this.transfer(item, -1);
      if (zip) {
        if (this.libraries !== 1 || !this.faces || this.maps.length !== this.row.members.length - 2) {
          return 'OBJ 依赖项不完整，请重新导出模型';
        }
        for (const item of this.row.members) {
          if (item.name !== 'source.obj' && item.name !== 'source.mtl' && !this.maps.includes(item.name)) {
            return '请检查材质引用的贴图文件名';
          }
        }
      }
      if (!this.active()) return '';
      const options = new picker.DocumentSaveOptions();
      options.newFileNames = [this.row.name];
      options.fileSuffixChoices = [zip ? 'OBJ ZIP|.zip' : 'STL|.stl'];
      const dialog = new picker.DocumentViewPicker(context);
      const uris = await dialog.save(options);
      if (!this.active() || uris.length === 0) return '';
      if (uris.length !== 1 || !destinationOK(uris[0], zip ? '.zip' : '.stl')) return '请选择一个新的同格式文件';
      await verifyFolder(this.base, this.row);
      if (!this.active()) return '';
      const target = await openGranted(uris[0], this.active);
      try {
        target.tryLock(true);
        const existing = await fs.stat(target.fd);
        if (!existing.isFile() || existing.size !== 0) return '目标非空或格式不可用，请使用新文件名';
        if (!this.active()) return '';
        if (zip) {
          await verifyFolder(this.base, this.row);
          // The picker and target lock can suspend. Check all descriptors before the first ZIP header.
          for (const item of this.row.members) {
            if (!this.active()) return '';
            const path = this.base + '/' + this.row.folder + '/' + item.name;
            const source = await fs.open(path, fs.OpenMode.READ_ONLY | fs.OpenMode.NOFOLLOW);
            try {
              if (!matches(await fs.stat(source.fd), item.stat)) return FAILED;
            } finally {
              await fs.close(source);
            }
          }
          if (!this.active()) return '';
          await verifyFolder(this.base, this.row);
          if (!this.active()) return '';
        }
        for (const item of this.row.members) {
          item.offset = this.written;
          if (zip) {
            const header = entryHeader(item, false);
            await this.write(target.fd, header, header.byteLength);
          }
          await this.transfer(item, target.fd);
        }
        await verifyFolder(this.base, this.row);
        if (zip) {
          const start = this.written;
          for (const item of this.row.members) {
            const header = entryHeader(item, true);
            await this.write(target.fd, header, header.byteLength);
          }
          const end = zipEnd(this.row.members.length, start, this.written - start);
          await this.write(target.fd, end, end.byteLength);
        }
        await fs.fsync(target.fd);
        // Keep bundle checks aligned with the standalone copy path after provider sync.
        await verifyFolder(this.base, this.row);
        const synced = await fs.stat(target.fd);
        if (!this.destination.accepts(synced, this.written)) return CONFLICT;
        if (synced.size !== this.written) return PARTIAL;
      } finally {
        await fs.close(target);
      }
      return zip ? '已导出 OBJ 压缩包，解压后请保留同目录的材质和贴图' : '已导出 STL';
    } catch (error) {
      if (this.destination.conflict) return CONFLICT;
      return this.written > 0 ? PARTIAL : (this.active() ? FAILED : '');
    }
  }
}

async function list0312(base: string, requestedName: string = ''): Promise<Saved0312[]> {
  const rows: Saved0312[] = [];
  try {
    if (!(await fs.access(base))) return rows;
    const parent = await fs.lstat(base);
    if (!parent.isDirectory() || parent.isSymbolicLink()) throw new Error('Invalid project folder');
    const names = await fs.listFile(base);
    for (const name of names) {
      if (requestedName && name !== requestedName) continue;
      try {
        if (name.startsWith('Export-')) await collectExport(base, name, rows);
        if (!allowedName(name)) continue;
        const st = await fs.lstat(base + '/' + name);
        if (st.isFile() && !st.isSymbolicLink() && st.size >= 12 && Number.isSafeInteger(st.size)) {
          rows.push(new Saved0312(name, st));
        }
      } catch (ignored) {
        // A file may have moved between enumeration and lstat.
      }
    }
  } catch (error) {
    throw new Error('Cannot list projects');
  }
  rows.sort(compareCopies);
  return rows;
}

function compareCopies(a: Saved0312, b: Saved0312): number {
  // Compare one tuple for all rows, including look-alikes and export bundles.
  if (a.recovery !== b.recovery) return a.recovery ? 1 : -1;
  if (a.stat.mtime !== b.stat.mtime) return b.stat.mtime - a.stat.mtime;
  const nsA = a.stat.mtimeNs ?? BigInt(Math.trunc(a.stat.mtime)) * BigInt(1000000000);
  const nsB = b.stat.mtimeNs ?? BigInt(Math.trunc(b.stat.mtime)) * BigInt(1000000000);
  if (nsA !== nsB) return nsA > nsB ? -1 : 1;
  if (a.stem !== b.stem) return a.stem > b.stem ? -1 : 1;
  if (a.serial.length !== b.serial.length) return b.serial.length - a.serial.length;
  if (a.serial !== b.serial) return a.serial > b.serial ? -1 : 1;
  if (a.name === b.name) return 0;
  return a.name > b.name ? -1 : 1;
}

function recoverySummary(rows: Saved0312[]): string {
  let count = 0;
  let bytes = 0;
  for (const row of rows) {
    if (row.recovery) {
      count++;
      bytes += row.stat.size;
    }
  }
  if (count === 0) return '';
  let size = bytes + ' B';
  if (bytes >= 1073741824) size = (bytes / 1073741824).toFixed(1) + ' GiB';
  else if (bytes >= 1048576) size = (bytes / 1048576).toFixed(1) + ' MiB';
  else if (bytes >= 1024) size = (bytes / 1024).toFixed(1) + ' KiB';
  return ' · 恢复副本 ' + count + ' 份，共 ' + size;
}

async function select0312(rows: Saved0312[], ui: PromptAction, active: () => boolean): Promise<number> {
  let start: number = 0;
  const summary = recoverySummary(rows);
  while (active()) {
    const end = Math.min(start + PAGE_SIZE, rows.length);
    const menu: promptAction.ActionMenuOptions = {
      title: '导出已有副本 ' + (start + 1) + '–' + end + ' / ' + rows.length + summary,
      buttons: [{ text: rows[start].name, color: rows[start].recovery ? '#AD5900' : '#0872D7' }]
    };
    for (let i = start + 1; i < end; i++) {
      menu.buttons.push({ text: rows[i].name, color: rows[i].recovery ? '#AD5900' : '#0872D7' });
    }
    const previous = start > 0 ? menu.buttons.length : -1;
    if (previous >= 0) menu.buttons.push({ text: '上一页', color: '#0872D7' });
    const next = end < rows.length ? menu.buttons.length : -1;
    if (next >= 0) menu.buttons.push({ text: '下一页', color: '#0872D7' });
    try {
      const answer = await ui.showActionMenu(menu);
      const n = answer.index;
      if (!Number.isInteger(n) || n < 0 || n >= menu.buttons.length) return -1;
      if (n === previous) start -= PAGE_SIZE;
      else if (n === next) start += PAGE_SIZE;
      else return start + n;
    } catch (dismissed) {
      return -1;
    }
  }
  return -1;
}

export default class DocumentSave0312 {
  private busy: boolean = false;

  public async choose(context: common.UIAbilityContext, ui: PromptAction,
    active: () => boolean, requestedName: string = '', folderName: string = ''): Promise<string> {
    if (this.busy || !active()) return '';
    this.busy = true;
    let writing: boolean = false;
    const destination = new Destination0316();
    try {
      const base = context.filesDir + '/BlenderProjects';
      if (requestedName && (!allowedName(requestedName) ||
          !/^Model_[0-9]{8}_[0-9]{6}(?:_[0-9]{3,})?\.blend$/.test(requestedName))) return COPY_GONE;
      if (folderName && (!requestedName || !folderNameOK(folderName))) return FOLDER_BAD;
      const rows = await list0312(base, requestedName);
      if (requestedName && (rows.length !== 1 || rows[0].name !== requestedName)) return COPY_GONE;
      if (!active()) return '';
      if (rows.length === 0) return '请先保存工程、PNG、EXR 或导出 OBJ、STL 到应用内的工程目录';
      const index = requestedName ? 0 : await select0312(rows, ui, active);
      if (index < 0 || !active()) return '';
      const selected = rows[index];
      if (selected.folder !== '') return await new Bundle0312(base, selected, active).save(context);
      const path = base + '/' + selected.name;
      const png = selected.name.toLowerCase().endsWith('.png');
      const exr = selected.name.toLowerCase().endsWith('.exr');
      const extension = exr ? '.exr' : (png ? '.png' : '.blend');
      const parent = await fs.lstat(base);
      if (!parent.isDirectory() || parent.isSymbolicLink() || !allowedName(selected.name)) return FAILED;
      const source = await fs.open(path, fs.OpenMode.READ_ONLY | fs.OpenMode.NOFOLLOW);
      try {
        if (!matches(await fs.stat(source.fd), selected.stat)) return FAILED;
        const block = new ArrayBuffer(CHUNK);
        let count = await first0315(source.fd, block, 12);
        if (count < 12 || count > selected.stat.size || !(exr ? exrHeaderOK(block) : headerOK(block, png))) {
          return '文件头不符合所选格式，请检查源文件';
        }
        if (!active()) return '';
        if (exr || png) {
          if (!(await renderBoundary(source.fd, block, count, selected.stat.size, png, active))) {
            return '图像不完整或结构不受支持，请检查源文件';
          }
          if (!active() || !matches(await fs.stat(source.fd), selected.stat)) return FAILED;
        }
        const folder = new NewFolder();
        if (!png && !exr && !folderName &&
            canIUse('SystemCapability.FileManagement.UserFileService.FolderSelection')) {
          const proposal = selected.name.slice(0, -6);
          if (folderNameOK(proposal)) {
            try {
              const choice = await ui.showActionMenu({
                title: '保存工程副本，请使用新文件名',
                buttons: [
                  { text: '系统另存文件', color: '#0872D7' },
                  { text: '选位置并新建文件夹 ' + proposal, color: '#0872D7' }
                ]
              });
              if (!active() || (choice.index !== 0 && choice.index !== 1)) return '';
              if (choice.index === 1) folderName = proposal;
            } catch (dismissed) {
              return '';
            }
          }
        }
        if (folderName) {
          if (!matches(await fs.lstat(path), selected.stat) ||
              !matches(await fs.stat(source.fd), selected.stat)) return FAILED;
          if (!active()) return '';
          const failure = await folder.create(context, folderName, active);
          if (failure) return failure;
          if (!folder.created || !active()) return '';
          if (!matches(await fs.lstat(path), selected.stat) ||
              !matches(await fs.stat(source.fd), selected.stat)) return FAILED;
          if (!active()) return '';
        }
        const options = new picker.DocumentSaveOptions();
        if (folder.created) options.defaultFilePathUri = folder.uri;
        options.newFileNames = [selected.name];
        options.fileSuffixChoices = [exr ? 'OpenEXR|.exr' : (png ? 'PNG|.png' : '今朝3D|.blend')];
        const dialog = new picker.DocumentViewPicker(context);
        let uris: string[];
        try {
          uris = await dialog.save(options);
        } catch (error) {
          return '系统另存未完成，请检查保存位置和文件名，应用内副本仍保留';
        }
        if (!active() || uris.length === 0) return folder.created ? CANCEL_FOLDER : '';
        if (uris.length !== 1 || !destinationOK(uris[0], extension)) {
          return '请选择一个新的同格式文件';
        }
        if (folder.created && !(await folder.contains(uris[0]))) {
          return '保存位置与新建文件夹不符，未写入内容。系统可能已预建空文件';
        }
        if (!matches(await fs.lstat(path), selected.stat) ||
            !matches(await fs.stat(source.fd), selected.stat)) return FAILED;
        if (!active()) return '';
        // Use only the exact picker grant. No CREATE, TRUNC, unlink or sibling paths.
        let target: fs.File;
        try {
          target = await openGranted(uris[0], active);
        } catch (error) {
          return active() ? NOT_OPEN : '';
        }
        try {
          try {
            target.tryLock(true);
          } catch (error) {
            return LOCKED;
          }
          const existing = await fs.stat(target.fd);
          if (!existing.isFile() || existing.size !== 0) return '目标非空或格式不可用，请使用新文件名';
          // Opening a provider and acquiring its lock can suspend after the picker check.
          if (!matches(await fs.stat(source.fd), selected.stat) ||
              !matches(await fs.lstat(path), selected.stat)) return FAILED;
          if (folder.created && !(await folder.contains(uris[0]))) return CONFLICT;
          let total: number = 0;
          while (total < selected.stat.size) {
            if (!active()) return writing ? PARTIAL : '';
            if (count <= 0 || count > block.byteLength || count > selected.stat.size - total) return writing ? PARTIAL : FAILED;
            if (!destination.accepts(await fs.stat(target.fd), total)) return CONFLICT;
            if (!active()) return writing ? PARTIAL : '';
            writing = true;
            const written = await fs.write(target.fd, block, { length: count });
            if (written !== count) return PARTIAL;
            total += count;
            if (total < selected.stat.size) count = await fs.read(source.fd, block);
          }
          await fs.fsync(target.fd);
          if (!matches(await fs.stat(source.fd), selected.stat) ||
              !matches(await fs.lstat(path), selected.stat)) return PARTIAL;
          const synced = await fs.stat(target.fd);
          if (!destination.accepts(synced, total)) return CONFLICT;
          if (synced.size !== selected.stat.size) return PARTIAL;
          if (folder.created && !(await folder.contains(uris[0]))) return PARTIAL;
        } finally {
          // Closing the only destination descriptor releases its lock.
          await fs.close(target);
        }
      } finally {
        await fs.close(source);
      }
      return '已导出所选副本';
    } catch (error) {
      if (destination.conflict) return CONFLICT;
      return writing ? PARTIAL : FAILED;
    } finally {
      this.busy = false;
    }
  }
}
