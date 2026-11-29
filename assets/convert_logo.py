"""Remove white background from logo, trim empty margins, and save as clean transparent PNG."""
from PIL import Image
import os

logo_dir = os.path.dirname(__file__)
img = Image.open(os.path.join(logo_dir, "logo.jpg")).convert("RGBA")
width, height = img.size

# Convert near-white background to transparent
# Use a threshold: if R > 210, G > 210, B > 210, treat as background
# Also calculate smooth alpha for subtle edge anti-aliasing
pixels = img.load()
for y in range(height):
    for x in range(width):
        r, g, b, a = pixels[x, y]
        # Check brightness/whiteness
        if r > 215 and g > 215 and b > 215:
            pixels[x, y] = (255, 255, 255, 0)
        elif r > 195 and g > 195 and b > 195:
            # edge blending
            alpha = int(255 * (1.0 - (min(r, g, b) - 195) / 20.0))
            alpha = max(0, min(255, alpha))
            pixels[x, y] = (r, g, b, alpha)

# Find bounding box of non-transparent content to trim excess padding
bbox = img.getbbox()
if bbox:
    # Add a tiny 4px margin
    m = 4
    crop_box = (
        max(0, bbox[0] - m),
        max(0, bbox[1] - m),
        min(width, bbox[2] + m),
        min(height, bbox[3] + m)
    )
    img = img.crop(crop_box)

out = os.path.join(logo_dir, "logo.png")
img.save(out, "PNG")
print(f"Saved trimmed transparent logo to {out}, size={img.size}")
