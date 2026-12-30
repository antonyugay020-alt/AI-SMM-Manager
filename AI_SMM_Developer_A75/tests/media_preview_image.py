"""Preview pictures for the source and result panes (1.4.1).

``QPixmap(path)`` gives a null picture for large phone photos (Qt refuses images over its
allocation limit) and ignores the EXIF rotation.  The reader scales while decoding, so a
50–200 MP photo is read at about the size of the pane, upright.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImageReader, QPixmap


def load_preview(path, box: QSize) -> QPixmap:
    reader = QImageReader(str(Path(path)))
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and box.width() > 0 and box.height() > 0:
        target = size.scaled(box * 2, Qt.AspectRatioMode.KeepAspectRatio)
        if 0 < target.width() < size.width():
            reader.setScaledSize(target)
    image = reader.read()
    return QPixmap.fromImage(image) if not image.isNull() else QPixmap()
