"""Locate stops and interpolate vehicle positions on a supplied LineString."""

from bisect import bisect_right
from itertools import accumulate, pairwise
from math import hypot

Coordinate = tuple[float, float]


class RouteGeometry:
    def __init__(self, coordinates: list[Coordinate], stops: list[Coordinate]) -> None:
        self.points = coordinates[:1]
        for point in coordinates[1:]:
            if point != self.points[-1]:
                self.points.append(point)
        if len(self.points) < 2:
            raise ValueError("Линия направления должна иметь ненулевую длину")
        self.offsets = list(accumulate(
            (hypot(b[0] - a[0], b[1] - a[1]) for a, b in pairwise(self.points)), initial=0.0,
        ))
        self.stops = [self._project(point) for point in stops]
        if any(a >= b for a, b in pairwise(self.stops)):
            raise ValueError("Порядок остановок не совпадает с направлением линии")

    def _project(self, point: Coordinate) -> float:
        candidates = []
        for index, (a, b) in enumerate(pairwise(self.points)):
            dx, dy = b[0] - a[0], b[1] - a[1]
            fraction = min(1.0, max(0.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / (dx**2 + dy**2)))
            distance = hypot(point[0] - (a[0] + fraction * dx), point[1] - (a[1] + fraction * dy))
            offset = self.offsets[index] + fraction * (self.offsets[index + 1] - self.offsets[index])
            candidates.append((distance, offset))
        return min(candidates)[1]

    def position(self, start: int, end: int, fraction: float) -> Coordinate:
        distance = self.stops[start] + fraction * (self.stops[end] - self.stops[start])
        index = min(bisect_right(self.offsets, distance) - 1, len(self.points) - 2)
        ratio = (distance - self.offsets[index]) / (self.offsets[index + 1] - self.offsets[index])
        a, b = self.points[index], self.points[index + 1]
        return a[0] + (b[0] - a[0]) * ratio, a[1] + (b[1] - a[1]) * ratio
