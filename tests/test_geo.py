from phoenix_leads.config import AREAS
from phoenix_leads.geo import Cell, grid, haversine_m


def test_haversine_one_degree_latitude():
    assert abs(haversine_m(36.0, -115.0, 37.0, -115.0) - 111_195) < 200


def test_grid_covers_area_exactly_without_gaps():
    area = AREAS["las-vegas-valley"]
    cells = grid(area, 2000)
    assert min(c.south for c in cells) == area.south
    assert max(c.north for c in cells) == area.north
    assert min(c.west for c in cells) == area.west
    assert max(c.east for c in cells) == area.east
    # cells are roughly the requested size
    for c in cells:
        assert 1500 < c.width_m <= 2100 and 1500 < c.height_m <= 2100
    # total area of cells equals the bounding box (no overlaps or gaps)
    total = sum((c.north - c.south) * (c.east - c.west) for c in cells)
    assert abs(total - (area.north - area.south) * (area.east - area.west)) < 1e-9


def test_split_makes_four_quarters():
    c = Cell(36.0, -115.2, 36.02, -115.18)
    kids = c.split()
    assert len(kids) == 4 and all(k.depth == 1 for k in kids)
    assert {k.key for k in kids} and len({k.key for k in kids}) == 4
    assert abs(sum(k.width_m * k.height_m for k in kids) - c.width_m * c.height_m) < 1.0


def test_radius_covers_corners():
    c = Cell(36.0, -115.2, 36.02, -115.18)
    lat, lng = c.center
    for corner in [(c.south, c.west), (c.south, c.east), (c.north, c.west), (c.north, c.east)]:
        assert haversine_m(lat, lng, *corner) <= c.radius_m() + 0.5
