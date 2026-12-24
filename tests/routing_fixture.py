"""Synthetic network distances for isolated route tests; never imported by production."""

def walking_fixture(points):
    return [[(abs(a[0]-b[0])+abs(a[1]-b[1]))*120000 for b in points] for a in points]
