// SPDX-License-Identifier: GPL-3.0-or-later
// 0.3.12 overlay. Keep the 0310j caller's import path and choose() contract.
import { common } from '@kit.AbilityKit';
import picker from '@ohos.file.picker';
import fs from '@ohos.file.fs';
import buffer from '@ohos.buffer';

const MAX_FILES: number = 32;
// Enable only for a dedicated WITH_IMAGE_WEBP build with matching Python scripts.
const STATIC_WEBP: boolean = true;
const SINGLE: string[] = ['.blend', '.obj', '.stl', '.png', '.jpg', '.jpeg', '.exr', '.hdr'];
const IMAGES: string[] = ['.png', '.jpg', '.jpeg'];

class Selection0312 {
  uri: string;
  target: string;
  constructor(uri: string, target: string) {
    this.uri = uri;
    this.target = target;
  }
}

// Don't enumerate provider directories or construct URIs for related files.
// Keep the original case of companion names for OBJ/MTL relative references.
function plan0312(uris: string[]): Selection0312[] {
  if (uris.length > MAX_FILES) throw new Error('Too many selected files');
  const items: Selection0312[] = [];
  const names: string[] = [];
  let directory: string = '';
  let materials: number = 0;
  let objects: number = 0;
  for (const uri of uris) {
    const path = uri.split('?')[0].split('#')[0];
    const split = path.lastIndexOf('/');
    const name = decodeURIComponent(path.substring(split + 1));
    const lower = name.toLowerCase();
    const suffix = lower.substring(lower.lastIndexOf('.'));
    if (uris.length === 1) {
      if (!SINGLE.includes(suffix) && !(STATIC_WEBP && suffix === '.webp')) throw new Error('Unsupported document');
      // No provider basename is used for standalone imports.
      return [new Selection0312(uri, 'source' + suffix)];
    }
    if (split < 1 || name !== name.trim() || name.startsWith('.') ||
      /[\\/:*?"<>|\x00-\x1f\x7f]/.test(name)) {
      throw new Error('Invalid bundle filename');
    }
    const parent = path.substring(0, split);
    if (directory !== '' && parent !== directory) throw new Error('Select one directory');
    directory = parent;
    if (names.includes(lower)) throw new Error('Duplicate filename');
    names.push(lower);
    if (suffix === '.obj') {
      objects++;
      items.unshift(new Selection0312(uri, 'source.obj'));
    } else if (suffix === '.mtl') {
      materials++;
      items.push(new Selection0312(uri, name));
    } else if (IMAGES.includes(suffix) && lower !== 'source' + suffix) {
      // source.png, source.jpg and source.jpeg are 0310 standalone import tokens.
      items.push(new Selection0312(uri, name));
    } else {
      throw new Error('Unsupported or reserved bundle filename');
    }
  }
  if (objects !== 1 || materials === 0) throw new Error('Choose one OBJ and its MTL files');
  return items;
}

const MAX_EXR: number = 256 * 1024 * 1024;
const BLOCK: number = 256 * 1024;

const MAX_WEBP: number = 64 * 1024 * 1024;

const MAX_HDR045: number = 136 * 1024 * 1024;

// Validate standalone Radiance RGBE without allocating a decoded image.
// The fixed-size comparison loop below feeds only bytes from the private copy.
class Radiance045 {
  private width: number = 0;
  private height: number = 0;
  private start: number = 0;
  private rle: boolean = false;
  private row: number = 0;
  private part: number = 0;
  private count: number = 0;
  private skip: number = 0;
  private legacy: boolean = true;

  constructor(v: DataView, size: number) {
    let line = '';
    let magic = false;
    let format = false;
    let p = 0;
    for (; p < Math.min(16384, v.byteLength); p++) {
      const b = v.getUint8(p);
      if (b === 10) {
        if (!magic) {
          if (line !== '#?RADIANCE' && line !== '#?RGBE') throw new Error('Invalid RGBE signature');
          magic = true;
        } else if (!line.length) {
          this.start = p + 1;
          break;
        } else if (line.startsWith('FORMAT=')) {
          if (format || line !== 'FORMAT=32-bit_rle_rgbe') throw new Error('Unsupported HDR encoding');
          format = true;
        }
        line = '';
      } else {
        if (b !== 9 && (b < 32 || b > 126)) throw new Error('Non-ASCII HDR header');
        line += String.fromCharCode(b);
      }
    }
    if (!this.start || !format) throw new Error('Incomplete HDR header');
    line = '';
    for (p = this.start; p < Math.min(this.start + 100, v.byteLength); p++) {
      const b = v.getUint8(p);
      if (b === 10) break;
      line += String.fromCharCode(b);
    }
    if (p >= this.start + 100 || p + 5 > v.byteLength ||
      !/^-Y[ \t]+[0-9]{1,7}[ \t]+\+X[ \t]+[0-9]{1,7}$/.test(line)) throw new Error('Unsupported HDR orientation');
    const fields = line.split(/[ \t]+/);
    this.width = Number(fields[3]);
    this.height = Number(fields[1]);
    if (!this.width || !this.height || this.width > 8192 || this.height > 4096 ||
      this.width * this.height > 8388608) throw new Error('HDR dimensions exceed limit');
    this.start = p + 1;
    this.rle = this.width >= 8 && v.getUint16(this.start) === 0x0202 && v.getUint8(this.start + 2) < 128;
    if (this.rle) {
      if (v.getUint16(this.start + 2) !== this.width || size - this.start < 12 * this.height) {
        throw new Error('Invalid HDR scanline');
      }
    } else if (size - this.start !== this.width * this.height * 4) {
      throw new Error('Invalid flat RGBE length');
    }
  }

  public feed(bytes: Uint8Array): void {
    let p = this.start;
    this.start = 0;
    if (!this.rle) {
      for (; p < bytes.length; p++) {
        if (this.part < 3 && bytes[p] !== 1) this.legacy = false;
        if (++this.part === 4) {
          if (this.legacy) throw new Error('Unsupported legacy RGBE run');
          this.legacy = true;
          this.part = 0;
        }
      }
      return;
    }
    while (p < bytes.length) {
      if (this.skip) {
        const take = Math.min(this.skip, bytes.length - p);
        this.skip -= take;
        p += take;
        continue;
      }
      if (this.row >= this.height) throw new Error('Trailing RGBE data');
      const b = bytes[p++];
      if (this.part < 4) {
        const want = this.part < 2 ? 2 : (this.part === 2 ? this.width >> 8 : this.width & 255);
        if (b !== want) throw new Error('Invalid RGBE row header');
        this.part++;
      } else {
        const n = b > 128 ? b - 128 : b;
        if (!n || this.count + n > this.width) throw new Error('Invalid RGBE run');
        this.skip = b > 128 ? 1 : n;
        this.count += n;
        if (this.count === this.width) {
          this.count = 0;
          if (++this.part === 8) {
            this.part = 0;
            this.row++;
          }
        }
      }
    }
  }

  public finish(): void {
    if (this.part || this.skip || (this.rle && this.row !== this.height)) throw new Error('Truncated RGBE image');
  }
}

// Seek only to bounded chunk headers. Pixel decoding remains Blender's job.
async function webp0316(fd: number, v: DataView, size: number): Promise<void> {
  if (v.getUint32(0) !== 0x52494646 || v.getUint32(4, true) + 8 !== size ||
      v.getUint32(8) !== 0x57454250) throw new Error('Invalid WebP');
  const head = new ArrayBuffer(18);
  const h = new DataView(head);
  let pos = 12;
  let width = 0;
  let height = 0;
  let flags = 0;
  let alpha = false;
  let image = false;
  for (let i = 0; i < 10 && pos < size; i++) {
    try {
      if (size - pos < 9 || fs.lseek(fd, pos, fs.WhenceType.SEEK_SET) !== pos) throw new Error('Short WebP');
    } catch (error) {
      throw new Error('Cannot seek WebP');
    }
    await readFull0315(fd, head, Math.min(18, size - pos));
    const tag = String.fromCharCode(h.getUint8(0), h.getUint8(1), h.getUint8(2), h.getUint8(3));
    const length = h.getUint32(4, true);
    pos += 8 + length + (length % 2);
    if (pos > size || !length) throw new Error('Invalid WebP chunk');
    if (tag === 'VP8X' && i === 0 && length === 10) {
      flags = h.getUint8(8);
      if ((h.getUint32(8, true) & 0xffffffc3) !== 0) throw new Error('Animated or reserved WebP');
      width = 1 + (h.getUint32(12, true) & 0xffffff);
      height = 1 + (h.getUint32(14, true) >>> 8);
    } else if (tag === 'ALPH' && !image && !alpha && (flags & 16) !== 0 && length > 1) {
      alpha = true;
    } else if (tag === 'VP8 ' || tag === 'VP8L') {
      if (image || (i > 0 && !width)) throw new Error('Unexpected WebP frame');
      let w = 0;
      let y = 0;
      if (tag === 'VP8 ') {
        if (length <= 10 || (h.getUint8(8) & 1) || h.getUint8(11) !== 0x9d || h.getUint16(12) !== 0x012a ||
            ((h.getUint32(8, true) & 0xffffff) >>> 5) + 10 > length ||
            alpha !== ((flags & 16) !== 0)) throw new Error('Invalid VP8');
        w = h.getUint16(14, true) & 16383;
        y = h.getUint16(16, true) & 16383;
      } else {
        if (alpha || length <= 5 || h.getUint8(8) !== 47 || (h.getUint8(12) & 224)) throw new Error('Invalid VP8L');
        const dims = h.getUint32(9, true);
        w = 1 + (dims & 16383);
        y = 1 + ((dims >>> 14) & 16383);
      }
      if (!w || !y || w * y > 16777216 || (width && (width !== w || height !== y))) {
        throw new Error('Unsupported WebP size');
      }
      image = true;
    } else if (!width || !['ICCP', 'EXIF', 'XMP '].includes(tag)) {
      throw new Error('Not a static WebP');
    }
  }
  if (!image || pos !== size) throw new Error('Incomplete WebP');
}

function same0315(a: fs.Stat, b: fs.Stat): boolean {
  return a.ino === b.ino && a.size === b.size && a.mtime === b.mtime && a.mtimeNs === b.mtimeNs;
}

function field0315(v: DataView, start: number, end: number): string {
  let name = '';
  for (let i = start; i < end && i <= start + 255; i++) {
    const c = v.getUint8(i);
    if (c === 0) return name;
    name += String.fromCharCode(c);
  }
  throw new Error('Invalid EXR field');
}

// Bounded preflight, not a pixel decoder. Accept Blender's single-view RGB(A) scanline subset.
function tail0315(v: DataView, size: number): number {
  const version = v.getUint32(4, true);
  if (version !== 2 && version !== 0x402) throw new Error('Unsupported EXR version');
  let cursor = 8;
  let height = 0;
  let lines = 0;
  const channels: string[] = [];
  while (v.getUint8(cursor) !== 0) {
    const name = field0315(v, cursor, v.byteLength);
    cursor += name.length + 1;
    const type = field0315(v, cursor, v.byteLength);
    cursor += type.length + 1;
    const end = cursor + 4 + v.getUint32(cursor, true);
    cursor += 4;
    if (end > v.byteLength || end > 65536) throw new Error('Large or truncated EXR header');
    if (name === 'channels') {
      if (channels.length || type !== 'chlist') throw new Error('Invalid EXR channels');
      while (cursor < end - 1) {
        const label = field0315(v, cursor, end);
        cursor += label.length + 1;
        if (!['R', 'G', 'B', 'A'].includes(label) || channels.includes(label) || cursor + 16 > end ||
          ![1, 2].includes(v.getUint32(cursor, true)) || v.getUint32(cursor + 8, true) !== 1 ||
          v.getUint32(cursor + 12, true) !== 1) throw new Error('Expected RGB(A) EXR');
        channels.push(label);
        cursor += 16;
      }
      if (cursor !== end - 1 || v.getUint8(cursor) !== 0) throw new Error('Malformed EXR channels');
    } else if (name === 'dataWindow') {
      if (height || type !== 'box2i' || end - cursor !== 16) throw new Error('Invalid EXR size');
      const width = v.getInt32(cursor + 8, true) - v.getInt32(cursor, true) + 1;
      height = v.getInt32(cursor + 12, true) - v.getInt32(cursor + 4, true) + 1;
      if (width < 1 || height < 1 || width > 16384 || height > 16384 ||
        width * height > 16777216) throw new Error('EXR dimensions exceed limit');
    } else if (name === 'compression') {
      const codec = v.getUint8(cursor);
      if (lines || type !== 'compression' || end - cursor !== 1 || codec > 4) throw new Error('Unsupported EXR codec');
      lines = codec === 4 ? 32 : (codec === 3 ? 16 : 1);
    } else if (name === 'multiView' || name === 'view' || name === 'tiles') {
      throw new Error('Choose one scanline image');
    }
    cursor = end;
  }
  if (!channels.includes('R') || !channels.includes('G') || !channels.includes('B') || !height || !lines) {
    throw new Error('Incomplete EXR header');
  }
  cursor++;
  const first = cursor + Math.ceil(height / lines) * 8;
  let last = 0;
  while (cursor < first) {
    const offset = v.getUint32(cursor, true);
    if (v.getUint32(cursor + 4, true) !== 0 || offset < first || offset + 8 >= size) {
      throw new Error('Invalid EXR offset table');
    }
    last = Math.max(last, offset);
    cursor += 8;
  }
  return last;
}

// A positive short read is progress. Only publish after all requested bytes arrive.
async function readFull0315(fd: number, bytes: ArrayBuffer, length: number): Promise<void> {
  try {
    let done = await fs.read(fd, bytes, { length: length });
    if (done < 1 || done > length) throw new Error('Unexpected read');
    if (done === length) return;
    const scratch = new ArrayBuffer(length - done);
    const view = new Uint8Array(bytes);
    while (done < length) {
      const count = await fs.read(fd, scratch, { length: length - done });
      if (count < 1 || count > length - done) throw new Error('Incomplete read');
      view.set(new Uint8Array(scratch, 0, count), done);
      done += count;
    }
  } catch (error) {
    throw new Error('Incomplete document read');
  }
}

// Some providers only allow sequential reads. Keep the existing stat guards in that case.
function rewind041(fd: number): boolean {
  try {
    return fs.lseek(fd, 0, fs.WhenceType.SEEK_SET) === 0;
  } catch (error) {
    return false;
  }
}

async function check0315(path: string, name: string, expected: fs.Stat, source: number): Promise<void> {
  try {
    const file = await fs.open(path, fs.OpenMode.READ_ONLY | fs.OpenMode.NOFOLLOW);
    try {
      if (!same0315(expected, await fs.stat(file.fd))) throw new Error('Stale copy');
      const exr = name === 'source.exr';
      const hdr = name === 'source.hdr';
      const webp = STATIC_WEBP && name === 'source.webp';
      const png = /\.png$/i.test(name);
      const length = Math.min(exr || webp || hdr ? BLOCK : (png ? 33 : 8), expected.size);
      const chunk = new ArrayBuffer(length);
      await readFull0315(file.fd, chunk, length);
      const v = new DataView(chunk);
      if (exr !== (length >= 4 && v.getUint32(0, true) === 20000630)) throw new Error('EXR filename mismatch');
      if (png) {
        if (expected.size < 58 || v.getUint32(0) !== 0x89504e47 || v.getUint32(4) !== 0x0d0a1a0a ||
            v.getUint32(8) !== 13 || v.getUint32(12) !== 0x49484452 ||
            v.getUint32(16) === 0 || v.getUint32(20) === 0) throw new Error('Invalid PNG header');
        // Check only the private staging copy. The provider may not support seeks.
        const last = expected.size - 12;
        if (fs.lseek(file.fd, last, fs.WhenceType.SEEK_SET) !== last) throw new Error('Cannot locate PNG end');
        const tail = new ArrayBuffer(12);
        await readFull0315(file.fd, tail, 12);
        const end = new DataView(tail);
        if (end.getUint32(0) !== 0 || end.getUint32(4) !== 0x49454e44 ||
            end.getUint32(8) !== 0xae426082) throw new Error('Incomplete PNG');
      }
      if (/\.jpe?g$/i.test(name) && (length < 3 || v.getUint16(0) !== 0xffd8 || v.getUint8(2) !== 0xff)) {
        throw new Error('JPEG filename mismatch');
      }
      if (webp) await webp0316(file.fd, v, expected.size);
      if (exr) {
        const last = tail0315(v, expected.size);
        const tail = new ArrayBuffer(8);
        // ReadOptions.offset is relative to the current cursor on some SDKs.
        if (fs.lseek(file.fd, last, fs.WhenceType.SEEK_SET) !== last) throw new Error('Cannot locate tail');
        await readFull0315(file.fd, tail, 8);
        if (last + 8 + new DataView(tail).getUint32(4, true) !== expected.size) throw new Error('Truncated EXR');
      }
      if (exr || webp || hdr) {
        const stream: Radiance045 | undefined = hdr ? new Radiance045(v, expected.size) : undefined;
        // copyFile may have consumed the provider descriptor. Reset both cursors explicitly.
        if (fs.lseek(source, 0, fs.WhenceType.SEEK_SET) !== 0 ||
          fs.lseek(file.fd, length, fs.WhenceType.SEEK_SET) !== length) throw new Error('Cannot position selected document');
        const reference = new ArrayBuffer(length);
        for (let offset = 0; offset < expected.size; offset += length) {
          const size = Math.min(length, expected.size - offset);
          if (offset > 0) await readFull0315(file.fd, chunk, size);
          await readFull0315(source, reference, size);
          if (buffer.compare(new Uint8Array(reference, 0, size), new Uint8Array(chunk, 0, size)) !== 0) {
            throw new Error('Selected document copy changed');
          }
          if (stream) stream.feed(new Uint8Array(chunk, 0, size));
        }
        if (stream) stream.finish();
      } else if (expected.size <= BLOCK && rewind041(source)) {
        // Bound extra provider traffic and memory. A same-size edit may not change coarse timestamps.
        if (fs.lseek(file.fd, 0, fs.WhenceType.SEEK_SET) !== 0) throw new Error('Cannot rewind private copy');
        const staged = new ArrayBuffer(expected.size);
        const original = new ArrayBuffer(expected.size);
        await readFull0315(file.fd, staged, expected.size);
        await readFull0315(source, original, expected.size);
        if (buffer.compare(new Uint8Array(staged), new Uint8Array(original)) !== 0) {
          throw new Error('Small document copy changed');
        }
      }
      if (!same0315(expected, await fs.lstat(path))) throw new Error('Changed copy');
    } finally {
      await fs.close(file);
    }
  } catch (error) {
    throw new Error('Invalid document copy');
  }
}

// A provider can preserve mtime across an in-place edit. Do not compare atime on reads.
function stableSource0316(a: fs.Stat, b: fs.Stat): boolean {
  return same0315(a, b) && a.ctime === b.ctime && a.ctimeNs === b.ctimeNs;
}

// Never infer ownership from a basename alone. Private staging can outlive a failed operation.
function owned0316(copied: Map<string, fs.Stat>, name: string, file: fs.Stat): boolean {
  try {
    const prior = copied.get(name);
    if (!prior || !file.isFile() || file.isSymbolicLink()) return false;
    return same0315(prior, file) && prior.ctime === file.ctime && prior.ctimeNs === file.ctimeNs;
  } catch (error) {
    return false;
  }
}

async function copy0312(item: Selection0312, folder: string, copied: Map<string, fs.Stat>): Promise<void> {
  try {
    const source = await fs.open(item.uri, fs.OpenMode.READ_ONLY);
    try {
      const info = await fs.stat(source.fd);
      if (!info.isFile() || info.size <= 0) throw new Error('Empty or invalid file');
      const target = folder + '/' + item.target;
      if (STATIC_WEBP && item.target === 'source.webp' && (info.size < 26 || info.size > MAX_WEBP)) {
        throw new Error('WebP size');
      }
      if (item.target === 'source.exr' && (info.size < 128 || info.size > MAX_EXR)) throw new Error('EXR size');
      if (item.target === 'source.hdr' && (info.size < 40 || info.size > MAX_HDR045)) throw new Error('HDR size');
      if (await fs.access(target)) throw new Error('Existing file');
      await fs.copyFile(source.fd, target);
      const written = await fs.lstat(target);
      if (!written.isFile() || written.isSymbolicLink() || written.size !== info.size) throw new Error('Incomplete copy');
      copied.set(item.target, written);
      if (!stableSource0316(info, await fs.stat(source.fd))) throw new Error('Changed input');
      await check0315(target, item.target, written, source.fd);
      if (!stableSource0316(info, await fs.stat(source.fd))) throw new Error('Input changed during verification');
    } finally {
      await fs.close(source);
    }
  } catch (err) {
    throw new Error('Cannot copy a selected document');
  }
}

export default class DocumentImport039 {
  private busy: boolean = false;

  public async choose(context: common.UIAbilityContext): Promise<string> {
    if (this.busy) return '';
    this.busy = true;
    try {
      const dialog = new picker.DocumentViewPicker(context);
      const options = new picker.DocumentSelectOptions();
      options.maxSelectNumber = MAX_FILES;
      options.fileSuffixFilters = ['今朝3D|.blend,.obj,.mtl,.stl,.png,.jpg,.jpeg,.exr,.hdr' + (STATIC_WEBP ? ',.webp' : '')];
      const uris = await dialog.select(options);
      if (uris.length === 0) return '';
      const items = plan0312(uris);
      const base = context.filesDir + '/BlenderProjects';
      // mkdtemp creates a private sibling of Import-* on the same filesystem.
      // The 0310 document scanner never sees this folder before publication.
      const prefix = base + '/.Pending0312-';
      let stage: string = '';
      let owner: bigint = 0n;
      try {
        await fs.mkdir(base, true);
        const parent = await fs.lstat(base);
        if (!parent.isDirectory() || parent.isSymbolicLink()) throw new Error('Invalid project folder');
        stage = await fs.mkdtemp(prefix + 'XXXXXX');
        const fresh = await fs.lstat(stage);
        if (!fresh.isDirectory() || fresh.isSymbolicLink() || (await fs.listFile(stage)).length !== 0) {
          throw new Error('Expected empty private directory');
        }
        owner = fresh.ino;
      } catch (err) {
        throw new Error('Cannot create staging directory');
      }
      const token = stage.substring(prefix.length);
      if (!stage.startsWith(prefix) || !/^[a-zA-Z0-9_-]{6}$/.test(token)) {
        throw new Error('Invalid staging path');
      }
      const copied: Map<string, fs.Stat> = new Map<string, fs.Stat>();
      const finalDir = base + '/Import-0312_' + token;
      try {
        for (const item of items) {
          const ready = await fs.lstat(stage);
          if (!ready.isDirectory() || ready.isSymbolicLink() || ready.ino !== owner) throw new Error('Stage changed');
          await copy0312(item, stage, copied);
        }
        const current = await fs.lstat(stage);
        if (!current.isDirectory() || current.isSymbolicLink() || current.ino !== owner ||
          (await fs.listFile(stage)).length !== items.length) throw new Error('Changed staging folder');
        if (await fs.access(finalDir)) throw new Error('Import already exists');
        // Earlier members may have changed while later files were being copied.
        for (const item of items) {
          if (!owned0316(copied, item.target, await fs.lstat(stage + '/' + item.target))) {
            throw new Error('Staged document changed');
          }
        }
        const ready = await fs.lstat(stage);
        if (!ready.isDirectory() || ready.isSymbolicLink() || ready.ino !== owner ||
          (await fs.listFile(stage)).length !== items.length || await fs.access(finalDir)) {
          throw new Error('Import destination changed');
        }
        await fs.rename(stage, finalDir);
      } catch (err) {
        try {
          // Only our unique unpublished staging directory may be removed.
          const failed = await fs.lstat(stage);
          if (!failed.isDirectory() || failed.isSymbolicLink() || failed.ino !== owner) throw new Error('Changed folder');
          for (const name of await fs.listFile(stage)) {
            const file = await fs.lstat(stage + '/' + name);
            if (!owned0316(copied, name, file)) throw new Error('Unverified staging file');
          }
          await fs.rmdir(stage);
        } catch (cleanup) {
          throw new Error('Import failed; staging folder retained');
        }
        throw new Error('Import failed');
      }
      return finalDir + '/' + items[0].target;
    } catch (error) {
      throw new Error('Could not import selected documents');
    } finally {
      this.busy = false;
    }
  }
}
