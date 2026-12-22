"""Enable surface_move for historical connectivity replay."""
ARM_NAME = "surface_move_on"

def apply():
    from hkjc_racing_engine import surface_move
    surface_move.ENABLED = True
