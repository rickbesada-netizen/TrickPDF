"""Makes the Windows build's icon and version details from trickpdf.py.

Usage: python packaging/build_assets.py OUTDIR
Writes OUTDIR/trickpdf.ico and OUTDIR/version_info.txt (for PyInstaller) and
prints the app version.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtGui import QGuiApplication  # noqa: E402

import trickpdf  # noqa: E402

VERSION_INFO = """VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', '{name}'),
      StringStruct('FileDescription', '{name}'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', '{name}'),
      StringStruct('LegalCopyright', ''),
      StringStruct('OriginalFilename', '{name}.exe'),
      StringStruct('ProductName', '{name}'),
      StringStruct('ProductVersion', '{version}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def main():
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    app = QGuiApplication([])  # noqa: F841 (painting the icon needs one)
    trickpdf.write_ico(os.path.join(out, "trickpdf.ico"))
    nums = tuple(int(x) for x in trickpdf.VERSION.split(".")) + (0,)
    with open(os.path.join(out, "version_info.txt"), "w", encoding="utf-8") as fh:
        fh.write(VERSION_INFO.format(nums=nums, name=trickpdf.APP_NAME, version=trickpdf.VERSION))
    print(trickpdf.VERSION)


if __name__ == "__main__":
    main()
