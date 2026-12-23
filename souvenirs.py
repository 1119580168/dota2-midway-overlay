"""Per-match souvenir state and the local Dark Carnival HUD icon reader."""
from pathlib import Path

import numpy as np
from PIL import Image


class Souvenirs:
    def __init__(self, data):
        self.by_item = {key: [] for key in data['relicDetails']}
        self.owner = {}
        self.stats = {}
        for row in data['affixes']:
            if row['category'] == 'souvenir':
                # A few affixes also reference an ability. Never join on the
                # translated name or a substring of the internal key.
                for key in row['keys']:
                    if key in self.by_item:
                        self.by_item[key].append(row)
                        self.owner[row['id']] = key
                        self.stats[row['id']] = row.get('stats', ())
        self.reset()

    def reset(self):
        self.gsi = None
        self.hud = ()
        self.pending = None
        self.manual = None
        self.demo = ()
        self.missed = 0

    @property
    def held(self):
        if self.manual is not None:
            return self.manual
        if self.demo:
            return self.demo
        if self.gsi:
            # If GSI exposes only a subset, accept a corroborating full HUD.
            if set(self.gsi) < set(self.hud) and not self.missed:
                return self.hud
            return self.gsi
        return self.hud

    @property
    def source(self):
        if self.manual is not None:
            return '手动'
        if self.demo:
            return '演示'
        if self.gsi:
            return 'GSI + 图标' if len(self.held) > len(self.gsi) else 'GSI'
        if self.hud:
            return '上次图标' if self.missed >= 3 else '图标'
        return '待识别'

    @property
    def status(self):
        return self.held, self.source, self.gsi

    def receive(self, names):
        if names is None:
            return
        current = tuple(dict.fromkeys(key for key in names if key in self.by_item))
        if self.gsi and self.gsi != current:
            self.hud, self.pending = (), None
        self.gsi = current

    def observe(self, names, manual=False):
        # Occlusion, cooldown and map transitions are not proof of loss.
        if not names:
            self.pending = None
            self.missed += 1
            return
        if manual or self.pending == names:
            self.hud = names
            self.missed = 0
        self.pending = names

    def toggle(self, item):
        if item not in self.by_item:
            return
        if item in self.held:
            self.manual = tuple(i for i in self.held if i != item)
        else:
            self.manual = (*self.held, item)

    def total(self):
        return sum(len(self.by_item[i]) for i in self.held)


# Panorama's SouvenirContainer is 220 logical px wide, 240 from the right.
# Its 64 px buttons have -10 px side margins. The inner art is 44 px wide.
_SIZE = 16
_y, _x = np.mgrid[:_SIZE, :_SIZE]
_DISC = np.hypot(_x + .5 - _SIZE/2, _y + .5 - _SIZE/2) < _SIZE * .425


def _feature(im, box=None):
    patch = im.resize((_SIZE, _SIZE), Image.Resampling.BILINEAR, box=box)
    pixels = np.asarray(patch, dtype=np.float32)[_DISC, :3]
    # Reject solid UI colours, then remove the effect of uniform dimming.
    if np.max(pixels.std(axis=0)) < 9:
        return None
    pixels -= pixels.mean()
    return pixels.ravel() / max(float(np.linalg.norm(pixels)), 1.e-4)


class RelicMatcher:
    def __init__(self, directory: Path, relics):
        # Identical artwork is shared by two pairs of hero-specific items.
        groups = {}
        vectors = []
        for key in sorted(relics):
            path = directory / (key + '.png')
            if not path.is_file():
                continue
            with Image.open(path) as im:
                vector = _feature(im.convert('RGB'))
            if vector is None:
                continue
            signature = vector.tobytes()
            if signature not in groups:
                groups[signature] = []
                vectors.append(vector)
            groups[signature].append(key)
        self.groups = list(groups.values())
        self.refs = np.asarray(vectors, dtype=np.float32)

    def scan(self, picture, pool, blocked=None):
        width, height = picture.size
        scale = height / 1080
        if height < 480 or width < height or len(self.groups) < 2:
            return None
        # Convert only the small region, even when Windows supplies RGBA frames.
        ox, oy = 0, 0
        if picture.mode != 'RGB':
            ox, oy = width-int(445*scale), height-int(220*scale)
            picture = picture.crop((ox, oy, width, height)).convert('RGB')
        pool = set(pool)

        def identify(offset, level):
            cx, cy = width - (350 - offset)*scale, height - (46 + 72*level)*scale
            r = 22*scale
            if blocked:
                l, t, right, b = blocked
                if l < cx+r and right > cx-r and t < cy+r and b > cy-r:
                    return None
            def sample(dx, dy):
                x, y = cx-ox+dx, cy-oy+dy
                return _feature(picture, (x-r, y-r, x+r, y+r))
            feature = sample(0, 0)
            if feature is None:
                return None
            scores = np.einsum('ij,j->i', self.refs, feature)
            # Panorama rounds scaled margins per icon. On native 720p a
            # one-pixel offset can move the second slot below the threshold.
            # Compare all alternatives at the refined position, too.
            if .68 <= scores.max() < .94:
                for dx, dy in ((-1,-1), (0,-1), (1,-1), (-1,0), (1,0),
                               (-1,1), (0,1), (1,1)):
                    shifted = sample(dx, dy)
                    if shifted is not None:
                        np.maximum(scores, np.einsum('ij,j->i', self.refs, shifted), out=scores)
            i = int(scores.argmax())
            best = float(scores[i])
            if best < .87:
                return None
            scores[i] = -1
            if best - float(scores.max()) < .035:
                return None
            keys = self.groups[i]
            if len(keys) == 1:
                return keys[0]
            unique = pool.intersection(keys)
            return next(iter(unique)) if len(unique) == 1 else None

        # A centered one/three-icon row and a two/four-icon row occupy
        # different lattices. Wrapped rows start at the left edge of the list.
        result = []
        wrapped = False
        for level in range(3):
            found = {x: identify(x, level) for x in range(-66, 67, 22)}
            even = [found[x] for x in (-66, -22, 22, 66)]
            odd = [found[x] for x in (-44, 0, 44)]
            if not any(even + odd):
                break
            if any(even) and any(odd):
                return None
            row = even if any(even) else odd
            # A gap or an incomplete centered pair is often a tooltip or
            # a cooldown mask. Do not replace a confirmed list with a subset.
            if all(row):
                result.insert(0, row)
            elif not level and not row[0] and not row[-1] and all(row[1:-1]):
                result.insert(0, row[1:-1])
                break
            elif not level and row[0] and not any(row[row.index(None):]):
                wrapped = True
                result.append(row[:row.index(None)])
                continue
            else:
                return None
            if len(row) != 4:
                break
        if not result or (wrapped and len(result) == 1):
            return None
        return tuple(dict.fromkeys(key for row in result for key in row))
