"""Generate the Windows PE version resource from the release version."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]

def version_resource(version):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Invalid release version")
    nums = tuple(map(int, version.split("."))) + (0,)
    if any(n > 65535 for n in nums):
        raise ValueError("Version exceeds PE resource field width")
    version4 = ".".join(map(str, nums))
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums!r}, prodvers={nums!r}, mask=0x3f,
    flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('CompanyName', '2.wav'),
    StringStruct('FileDescription', 'YUBSUB'),
    StringStruct('FileVersion', {version4!r}),
    StringStruct('InternalName', 'YUBSUB'),
    StringStruct('LegalCopyright', 'Copyright 2026 Uriah Chanda'),
    StringStruct('OriginalFilename', 'YUBSUB.exe'),
    StringStruct('ProductName', 'YUBSUB'),
    StringStruct('ProductVersion', {version!r})
  ])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])
"""

if __name__ == "__main__":
    version = (ROOT / "windows-app/VERSION").read_text().strip()
    out = ROOT / "build/YUBSUB-version.txt"
    out.parent.mkdir(exist_ok=True)
    out.write_text(version_resource(version), encoding="utf-8")
