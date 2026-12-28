# Third-party software in the AppImage

PyCryptoVault has the MIT license. The AppImage also includes these programs and libraries, without changes. Their licenses are in the AppImage: to see them, extract it with `--appimage-extract`.

| Software | License | Source code |
| --- | --- | --- |
| Qt and PySide6 | LGPL 3 | [Qt](https://download.qt.io/official_releases/qt/), [PySide6](https://download.qt.io/official_releases/QtForPython/pyside6/) |
| xclip | GPL 2 or later | `xclip-source.tar`, next to the AppImage in each [release](https://github.com/msoto5/PyCryptoVault/releases) |
| Python and the libraries that it includes | PSF and others | [python-build-standalone](https://github.com/astral-sh/python-build-standalone) |
| Python packages | In the `.dist-info` folder of each one | [PyPI](https://pypi.org) |
| X11 libraries of Debian 12 | MIT, BSD and similar | [Debian](https://snapshot.debian.org/archive/debian/20261215T000000Z/) |
| Icons of the window | ISC and MIT | [Lucide](https://lucide.dev) |
| AppImage runtime | MIT, and LGPL 2 for libfuse | [type2-runtime](https://github.com/AppImage/type2-runtime) |

The exact versions are in [`requirements-gui.txt`](https://github.com/msoto5/PyCryptoVault/blob/main/requirements-gui.txt) and [`downloads.txt`](https://github.com/msoto5/PyCryptoVault/blob/main/packaging/downloads.txt).

You can replace any of these libraries with your own version: extract the AppImage, change the files and package the folder again with [`appimagetool`](https://github.com/AppImage/appimagetool).
