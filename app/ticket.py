from io import BytesIO
import barcode
from barcode.writer import SVGWriter
from markupsafe import Markup


def ticket_number(booking):
    return f'MQ{booking.id:08d}'


def barcode_svg(value):
    """Code 128 barcode as inline SVG."""
    out = BytesIO()
    barcode.get('code128', value, writer=SVGWriter()).write(
        out, {'module_width': 0.35, 'module_height': 16, 'font_size': 9, 'text_distance': 4, 'quiet_zone': 3})
    svg = out.getvalue().decode()
    return Markup(svg[svg.index('<svg'):])
