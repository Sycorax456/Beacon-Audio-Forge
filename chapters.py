"""Orden y nombres de capitulo (clave = nombre base del archivo, sin sufijo de idioma)."""

CHAPTER_ORDER = [
    ("an_emergency_call", "01 - An Emergency Call"),
    ("remnants", "02 - Remnants"),
    ("claws_of_the_horde", "03 - Claws of the Horde"),
    ("ulterior_motives", "04 - Ulterior Motives"),
    ("inner_recesses", "05 - Inner Recesses"),
    ("losing_grip_on_ourselves", "06 - Losing Grip on Ourselves"),
    ("the_keeper", "07 - The Keeper"),
    ("a_planted_seed_will_grow", "08 - A Planted Seed Will Grow"),
    ("the_cruelest_intentions", "09 - The Cruelest Intentions"),
    ("the_craftsmans_tools", "10 - The Craftsman's Tools"),
    ("reunion", "11 - Reunion"),
    ("the_ride", "12 - The Ride"),
    ("casualties", "13 - Casualties"),
    ("an_evil_within", "15 - An Evil Within"),
    ("dlc1_chapter1", "DLC1 - 01 - An Oath"),
    ("dlc1_chapter2", "DLC1 - 02 - Crossing Paths"),
    ("dlc2_chapter3", "DLC2 - 03 - Illusions"),
    ("dlc2_chapter4", "DLC2 - 04 - A Ghost is Born"),
    ("dlc_box_stage_0_main", "DLC - The Executioner"),
]


CHAPTER_NAMES = dict(CHAPTER_ORDER)


def display_name(base):
    """'ulterior_motives' -> '04 - Ulterior Motives'; si no se conoce, el propio nombre."""
    return CHAPTER_NAMES.get(base, base)


def sort_key(base):
    for i, (k, _) in enumerate(CHAPTER_ORDER):
        if k == base:
            return (0, i, base)
    return (1, 0, base)
