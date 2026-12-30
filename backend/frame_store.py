"""Disk-backed frame sequence. Slices and ping-pong only copy references."""
from pathlib import Path

from PIL import Image


class Frames:
    def __init__(self, root, items=None):
        self.root = root
        self.items = items or []

    def __len__(self):
        return len(self.items)

    def __getitem__(self, index):
        item = self.items[index]
        if isinstance(index, slice):
            return Frames(self.root, item)
        if isinstance(item, Path):
            with Image.open(item) as image:
                return image.copy()
        return item

    def __add__(self, other):
        return Frames(self.root, self.items + (other.items if isinstance(other, Frames) else other))

    def append(self, image):
        path = self.root / f"square_{len(self)}.png"
        image.save(path, compress_level=1)
        self.items.append(path)
