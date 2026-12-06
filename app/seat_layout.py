"""Seat layouts. Each tier is (name, price in rupees, row letters, seats per row), screen to back."""


def _layout(*tiers):
    return list(tiers)


S, G, P, R = 'Silver', 'Gold', 'Platinum', 'Recliner'
LAYOUTS = {
    'classic': _layout((S, 180, 'AB', 12), (G, 250, 'CDE', 12), (P, 350, 'FG', 12), (R, 500, 'H', 8)),
    'compact': _layout((S, 150, 'AB', 10), (G, 220, 'CD', 10), (P, 300, 'E', 10), (R, 450, 'F', 6)),
    'grand': _layout((S, 200, 'ABC', 16), (G, 280, 'DEFG', 16), (P, 400, 'HI', 14), (R, 600, 'J', 10)),
    'royal': _layout((G, 300, 'ABC', 12), (P, 420, 'DE', 10), (R, 650, 'FG', 8)),
    'budget': _layout((S, 120, 'ABCD', 14), (G, 180, 'EFG', 14), (P, 240, 'H', 14)),
    'imax': _layout((S, 250, 'ABC', 16), (G, 350, 'DEF', 16), (P, 480, 'GHI', 16), (R, 750, 'JK', 10)),
    'lounge': _layout((P, 450, 'AB', 8), (R, 700, 'CDE', 6)),
    'city': _layout((S, 160, 'ABC', 12), (G, 230, 'DEF', 14), (P, 320, 'GH', 16)),
    'metro': _layout((S, 170, 'A', 10), (G, 260, 'BCDE', 12), (P, 360, 'FG', 14), (R, 520, 'H', 8)),
    'studio': _layout((S, 140, 'AB', 8), (G, 210, 'CDE', 10), (R, 400, 'F', 6)),
    'regal': _layout((S, 190, 'AB', 14), (G, 270, 'CD', 14), (P, 380, 'EFG', 12), (R, 550, 'HI', 8)),
    'family': _layout((S, 130, 'ABCDE', 10), (G, 200, 'FGH', 12), (R, 380, 'I', 8)),
}


def get_layout(key):
    return LAYOUTS.get(key) or LAYOUTS['classic']


def seat_info(key):
    """{seat code: (tier name, price)} for a layout."""
    return {f'{r}{n}': (tier, price) for tier, price, rows, count in get_layout(key)
            for r in rows for n in range(1, count + 1)}


def total_price(seats, key):
    """Validate the selection and return the total. Raises ValueError."""
    info = seat_info(key)
    if not seats or len(set(seats)) != len(seats) or any(s not in info for s in seats):
        raise ValueError('Choose at least one valid seat.')
    return sum(info[s][1] for s in seats)
