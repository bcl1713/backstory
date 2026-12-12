"""Rebuild original opaque book-mark icons using only Python's standard library.

The book stays inside the maskable central 80%-diameter safe circle.
"""
from pathlib import Path
import json
import struct
import zlib

ROOT = Path(__file__).resolve().parents[1] / "static" / "icons"
project = ROOT.parents[1]
tokens = json.loads((project / 'node_modules/@bcl/design-system/tokens.json').read_text())['themes']['dark']
canvas = bytes.fromhex(tokens['bg-canvas'][1:])
accent = bytes.fromhex(tokens['accent-primary'][1:])
manifest = ROOT.parent / 'manifest.webmanifest'
metadata = json.loads(manifest.read_text())
metadata['theme_color'] = metadata['background_color'] = tokens['bg-canvas']
manifest.write_text(json.dumps(metadata, indent=2) + '\n')
(project / 'templates/pwa-color.txt').write_text(tokens['bg-canvas'])


def chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


for size in (192, 512):
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            u, v = x / size, y / size
            color = canvas
            if .25 <= u < .75 and .27 <= v < .73:
                color = accent
                if .48 <= u < .52 or (.30 <= u < .45 or .55 <= u < .70) and any(a <= v < a + .025 for a in (.37, .47, .57)):
                    color = canvas
            rows.extend(color)
    raw = b'\x89PNG\r\n\x1a\n'
    raw += chunk(b'IHDR', struct.pack('>IIBBBBB', size, size, 8, 2, 0, 0, 0))
    raw += chunk(b'IDAT', zlib.compress(bytes(rows), 9)) + chunk(b'IEND', b'')
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / f'backstory-{size}.png').write_bytes(raw)
