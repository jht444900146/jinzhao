# SPDX-License-Identifier: GPL-3.0-or-later
"""Check tracked snapshot bytes in a fresh checkout. No network or SDK required."""
from pathlib import Path
import hashlib,re,sys
here=Path(__file__).resolve().parent
root=here.parent
seen=set()
for row in (here/'SHA256SUMS').read_text('utf-8').splitlines():
    h,k=row.split('  ',1)
    p=root/k
    if not (re.fullmatch('[0-9a-f]{64}',h) and k not in seen and k.startswith(('app/','engine/','source-info/native/')) and
            '..' not in k.split('/') and '\\' not in k and ':' not in k and p.is_file() and not p.is_symlink()):
        sys.exit('Invalid or missing path: '+k)
    if hashlib.sha256(p.read_bytes()).hexdigest()!=h:sys.exit('Mismatch: '+k)
    seen.add(k)
if not seen:sys.exit('Empty inventory')
print('PASS',len(seen),'source and runtime files')
