from PIL import Image, ImageDraw
import os
os.makedirs('icons', exist_ok=True)

def draw(size, maskable=False):
    img = Image.new('RGBA', (size, size), (248, 250, 252, 255))
    d = ImageDraw.Draw(img)
    pad = int(size * 0.12) if maskable else 0
    # triangle prism
    pts = [(size//2, int(size*0.18)), (size - int(size*0.18), size - int(size*0.18)), (int(size*0.18), size - int(size*0.18))]
    d.polygon(pts, fill=(37, 99, 235, 255))
    inner = [(size//2, int(size*0.18)), (size - int(size*0.34), int(size*0.5)), (int(size*0.34), int(size*0.5))]
    d.polygon(inner, fill=(96, 165, 250, 178))
    return img

for size, name in [(192, 'icon-192.png'), (512, 'icon-512.png'), (512, 'icon-maskable-512.png'), (180, 'apple-touch-icon.png')]:
    maskable = 'maskable' in name
    img = draw(size, maskable)
    img.save(os.path.join('icons', name))
print('done')