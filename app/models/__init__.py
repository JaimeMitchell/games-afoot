__all__ = ["Hunt", "Location", "Progress"]


def __getattr__(name):
    if name == "Hunt":
        from .hunt import Hunt
        return Hunt
    if name == "Location":
        from .location import Location
        return Location
    if name == "Progress":
        from .progress import Progress
        return Progress
    raise AttributeError(name)