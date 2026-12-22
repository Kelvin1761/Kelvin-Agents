"""Enable draw_style for historical connectivity replay."""
ARM_NAME = "draw_style_on"

def apply():
    from hkjc_racing_engine import draw_style
    draw_style.ENABLED = True
