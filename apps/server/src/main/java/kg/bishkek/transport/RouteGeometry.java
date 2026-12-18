package kg.bishkek.transport;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Map;

final class RouteGeometry {
    private record Point(double x, double y) {}
    private final List<Point> points = new ArrayList<>();
    private final double[] offsets;
    private final double[] stops;

    RouteGeometry(List<List<Number>> coordinates, List<Simulation.Stop> locations) {
        for (var coordinate : coordinates) {
            Point point = new Point(coordinate.get(0).doubleValue(), coordinate.get(1).doubleValue());
            if (points.isEmpty() || !point.equals(points.getLast())) points.add(point);
        }
        if (points.size() < 2) throw new IllegalArgumentException("LineString has zero length");
        offsets = new double[points.size()];
        for (int i = 1; i < offsets.length; i++) {
            Point a = points.get(i - 1), b = points.get(i);
            offsets[i] = offsets[i - 1] + Math.hypot(b.x() - a.x(), b.y() - a.y());
        }
        stops = locations.stream().mapToDouble(stop -> project(new Point(stop.longitude(), stop.latitude()))).toArray();
        for (int i = 1; i < stops.length; i++) {
            if (stops[i - 1] >= stops[i]) throw new IllegalArgumentException("Stops are out of order");
        }
    }

    private double project(Point point) {
        double distance = Double.MAX_VALUE;
        double offset = 0;
        for (int i = 0; i + 1 < points.size(); i++) {
            Point a = points.get(i), b = points.get(i + 1);
            double dx = b.x() - a.x(), dy = b.y() - a.y();
            double ratio = Math.clamp(((point.x() - a.x()) * dx + (point.y() - a.y()) * dy)
                    / (dx * dx + dy * dy), 0, 1);
            double candidate = Math.hypot(point.x() - (a.x() + ratio * dx), point.y() - (a.y() + ratio * dy));
            if (candidate < distance) {
                distance = candidate;
                offset = offsets[i] + ratio * (offsets[i + 1] - offsets[i]);
            }
        }
        return offset;
    }

    Map<String, Object> position(int from, int to, double fraction) {
        double distance = stops[from] + fraction * (stops[to] - stops[from]);
        int search = Arrays.binarySearch(offsets, distance);
        int i = Math.min(search >= 0 ? search : -search - 2, points.size() - 2);
        double ratio = (distance - offsets[i]) / (offsets[i + 1] - offsets[i]);
        Point a = points.get(i), b = points.get(i + 1);
        return Json.obj("longitude", a.x() + ratio * (b.x() - a.x()), "latitude", a.y() + ratio * (b.y() - a.y()));
    }
}
