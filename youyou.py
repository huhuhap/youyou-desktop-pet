import math
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter
from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import QWidget


ART = Path(__file__).parent
SPRITE_CROP = (187, 86, 995, 1193)
FRAME_SIZE = (192, 264)
MESH_STEP = 12
EXPRESSION_STEPS = 24
HOVER_RESPONSE = 23.0


def load_sprite(filename):
    with Image.open(ART / filename) as source:
        return source.convert("RGBA").crop(SPRITE_CROP).resize(FRAME_SIZE, Image.Resampling.LANCZOS)


def sprite_pixmap(frame):
    data = frame.tobytes()
    image = QImage(data, frame.width, frame.height, frame.width * 4, QImage.Format_RGBA8888)
    return QPixmap.fromImage(image)


def eye_expressions(idle, alert):
    """Keep one silhouette and use the alert art only around the eyes."""
    mask = Image.new("L", FRAME_SIZE)
    draw = ImageDraw.Draw(mask)
    draw.ellipse((64, 96, 103, 132), fill=255)
    draw.ellipse((116, 78, 153, 113), fill=255)
    alert = Image.composite(alert, idle, mask.filter(ImageFilter.GaussianBlur(1.7)))
    return [Image.blend(idle, alert, i / EXPRESSION_STEPS) for i in range(EXPRESSION_STEPS + 1)]


class SpriteMotion:
    # The influence falls off before the ear roots, face and paws.
    REGIONS = (
        (.17, .21, .24, .18, -4, 7, 0),
        (.75, .08, .25, .16, 5, 7, .6),
        (.88, .55, .27, .17, 10, -6, 1.7),
    )

    def __init__(self):
        width, height = FRAME_SIZE
        step = MESH_STEP
        columns = width // step + 1
        self.cells = []
        for y in range(0, height, step):
            for x in range(0, width, step):
                i = (y // step) * columns + x // step
                self.cells.append(((x, y, x + step, y + step), i, i + columns, i + columns + 1, i + 1))
        self.points = []
        for y in range(0, height + 1, step):
            for x in range(0, width + 1, step):
                offsets = []
                for region, (cx, cy, rx, ry, dx, dy, _) in enumerate(self.REGIONS):
                    distance = ((x / width - cx) / rx) ** 2 + ((y / height - cy) / ry) ** 2
                    weight = max(0, 1 - distance) ** 2
                    if weight:
                        offsets.append((region, dx * weight, dy * weight))
                self.points.append((x, y, offsets))

    def pose(self, expression, phase, strength):
        swings = [math.sin(phase + delay) * strength for *_, delay in self.REGIONS]
        points = []
        for x, y, offsets in self.points:
            for region, dx, dy in offsets:
                x -= dx * swings[region]
                y -= dy * swings[region]
            points.append((x, y))
        mesh = [(box, points[tl] + points[bl] + points[br] + points[tr])
                for box, tl, bl, br, tr in self.cells]
        return sprite_pixmap(expression.transform(FRAME_SIZE, Image.Transform.MESH, mesh,
                                                  Image.Resampling.BICUBIC))


class Youyou(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedSize(112, 144)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("柚柚小熊猫，左键单击展开或收起气泡，右键打开菜单")
        idle = load_sprite("youyou.png")
        self.sprite = sprite_pixmap(idle)
        self.expressions = eye_expressions(idle, load_sprite("youyou-alert.png"))
        self.motion = SpriteMotion()
        self.frame = self.sprite
        self.target = self.level = self.velocity = self.phase = self.last_frame = 0.0
        self.motion_timer = QTimer(self, interval=16, timerType=Qt.PreciseTimer)
        self.motion_timer.timeout.connect(self.animate)

    def enterEvent(self, event):
        self.target = 1.0
        if not self.motion_timer.isActive():
            self.last_frame = time.perf_counter()
            self.motion_timer.start()

    def leaveEvent(self, event):
        self.target = 0.0

    def reset_pose(self):
        self.motion_timer.stop()
        self.target = self.level = self.velocity = self.phase = 0.0
        self.frame = self.sprite
        self.update()

    def hideEvent(self, event):
        self.reset_pose()

    def animate(self):
        now = time.perf_counter()
        dt = now - self.last_frame
        self.last_frame = now
        # A critically damped spring preserves velocity when the cursor reverses direction.
        delta = self.level - self.target
        carry = self.velocity + HOVER_RESPONSE * delta
        decay = math.exp(-HOVER_RESPONSE * dt)
        self.level = self.target + (delta + carry * dt) * decay
        self.velocity = (self.velocity - HOVER_RESPONSE * carry * dt) * decay
        if self.target == 0 and self.level < .003 and abs(self.velocity) < .07:
            self.reset_pose()
            return
        self.phase = (self.phase + math.tau * dt / 1.46) % math.tau
        # The eyes wake a little ahead of the ear and tail movement.
        eyes = min(1.0, max(0.0, (self.level - .12) / .68))
        eyes = eyes * eyes * (3 - 2 * eyes)
        expression = self.expressions[round(eyes * EXPRESSION_STEPS)]
        self.frame = self.motion.pose(expression, self.phase, self.level)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.scale(self.width() / 112, self.height() / 144)
        painter.translate(56, 140 - 1.6 * self.level)
        painter.rotate(-2.2 * self.level)
        target = QRectF(-48, -132, 96, 132)
        painter.drawPixmap(target, self.frame, QRectF(self.frame.rect()))
        painter.end()
