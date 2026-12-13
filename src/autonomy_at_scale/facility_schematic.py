"""Publication schematic of the static ME570 facility."""

import argparse
from math import isfinite
from pathlib import Path
from statistics import mean

from matplotlib import rc_context
from matplotlib.axes import Axes
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.collections import LineCollection
from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties, findfont
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.typing import LineStyleType
from shapely.affinity import rotate
from shapely.geometry import MultiLineString, Point
from shapely.ops import nearest_points

from autonomy_at_scale.facility import Facility, build_facility
from autonomy_at_scale.facility_render import _draw_edges, _polygon

_SERIF = ("Times New Roman", "Liberation Serif", "DejaVu Serif")
_INK = "#24282a"


def _render_detailed_schematic(
    facility: Facility,
    *,
    width_inches: float = 3.5,
    monochrome: bool = False,
) -> tuple[Figure, Axes]:
    """Draw the facility at equal metric scale using the supplied static geometry."""
    if not isfinite(width_inches) or width_inches <= 0.2:
        raise ValueError("figure width must exceed the combined 0.2-inch side margins")
    font = FontProperties(fname=findfont(FontProperties(family=_SERIF)), size=7.6)
    x0, y0, x1, y1 = facility.workspace.bounds
    map_width = width_inches - 0.2
    map_height = map_width * (y1 - y0) / (x1 - x0)
    height = map_height + 0.68
    figure = Figure(figsize=(width_inches, height), facecolor="white")
    FigureCanvasAgg(figure)
    ax = figure.add_axes(
        (0.1 / width_inches, 0.58 / height, map_width / width_inches, map_height / height)
    )
    ax.set(xlim=(x0, x1), ylim=(y0, y1), aspect="equal")
    ax.set_axis_off()

    route, walk, bypass, crossing, narrow, buffer = (
        ("#373737", "#686868", "#e6e6e6", "#747474", "#d1d1d1", "#a9a9a9")
        if monochrome
        else ("#344f62", "#845c51", "#e0e8ec", "#856b58", "#e1d9cf", "#a8b9ae")
    )
    _polygon(ax, facility.workspace, "white", "facility-perimeter", border=_INK)
    # The perimeter stroke is centred on the actual workspace boundary.
    ax.patches[0].set_clip_on(False)
    _polygon(
        ax,
        facility.bypass_space,
        bypass,
        "perimeter-bypass",
        border="#a0a8ad" if not monochrome else "#a3a3a3",
    )
    _polygon(
        ax,
        facility.pedestrian_space,
        "#f9f4f0" if not monochrome else "#f5f5f5",
        "pedestrian-space",
    )
    _polygon(ax, facility.passage.region, narrow, "narrow-passage", border=_INK)
    for region in facility.crossings:
        _polygon(
            ax,
            region.region,
            "#fafafa",
            f"crossing-{region.identifier}",
            border=crossing,
            hatch="////",
        )

    for destination in facility.destinations:
        _polygon(
            ax,
            destination.footprint,
            "#f4f4f1" if not monochrome else "#f3f3f3",
            f"destination-{destination.identifier}",
            border=_INK,
        )
        label = {
            "break_room": "Break\nroom",
            "staff_entrance": "Staff\nentrance",
        }.get(destination.identifier, destination.name)
        if destination.identifier in {"A", "B", "C", "D"}:
            label = destination.identifier
        ax.text(
            *destination.reference,
            label,
            fontproperties=font,
            linespacing=1,
            color=_INK,
            ha="center",
            va="center",
            zorder=8,
            gid=f"label-{destination.identifier}",
        )

    for parking in facility.buffers:
        _polygon(ax, parking.region, buffer, f"parking-{parking.identifier}", border=_INK)

    # Both travel directions use the same throat. Draw its direction symbol separately.
    access = {"dock_access", "buffer_entry_access", "buffer_exit_access"}
    _draw_edges(
        ax,
        facility.robot,
        (edge for edge in facility.robot.edges if edge.infrastructure in access),
        route,
        "robot-local-access",
        width=0.33,
    )
    _draw_edges(
        ax,
        facility.robot,
        (
            edge
            for edge in facility.robot.edges
            if edge.infrastructure not in access and edge.infrastructure != "narrow"
        ),
        route,
        "robot-routes",
        width=0.47,
    )
    _draw_edges(
        ax,
        facility.pedestrian,
        facility.pedestrian.edges,
        walk,
        "pedestrian-routes",
        width=0.63,
        style="dashed",
    )
    west, east = (facility.robot.vertices[name].position for name in facility.passage.entrances)
    passage = ax.annotate(
        "",
        xy=east,
        xytext=west,
        zorder=7,
        arrowprops={
            "arrowstyle": "<->",
            "color": _INK,
            "linewidth": 0.6,
            "mutation_scale": 6,
            "shrinkA": 0.9,
            "shrinkB": 0.9,
        },
    )
    passage.set_gid("narrow-passage-directions")

    metre = map_width / (x1 - x0)
    scale_y = y0 - 0.17 / metre
    scale_x = x0 + 0.5
    ax.plot(
        [scale_x, scale_x + 10],
        [scale_y, scale_y],
        color=_INK,
        linewidth=0.7,
        marker="|",
        markersize=4,
        markeredgewidth=0.65,
        clip_on=False,
        gid="metric-scale",
    )
    ax.annotate(
        "10 m",
        (scale_x + 10, scale_y),
        xytext=(5, 0),
        textcoords="offset points",
        ha="left",
        va="center",
        fontproperties=font,
        color=_INK,
        annotation_clip=False,
    )

    # Matplotlib fills each legend column before advancing to the next.
    handles = [
        Line2D([], [], color=route, linewidth=0.65, label="Robot routes"),
        Line2D([], [], color=walk, linewidth=0.75, linestyle="dashed", label="Pedestrian paths"),
        Patch(
            facecolor=bypass,
            edgecolor="#8f969a" if not monochrome else "#898989",
            linewidth=0.5,
            label="Perimeter bypass",
        ),
        Patch(
            facecolor="white",
            edgecolor=crossing,
            linewidth=0.5,
            hatch="////",
            label="Shared crossings",
        ),
        Patch(facecolor=narrow, edgecolor=_INK, linewidth=0.5, label="Narrow passage"),
        Patch(facecolor=buffer, edgecolor=_INK, linewidth=0.5, label="Parking buffers"),
    ]
    figure.legend(
        handles=handles,
        loc="lower center",
        bbox_to_anchor=(0.5, 0.04 / height),
        ncols=3,
        prop=font,
        labelcolor=_INK,
        frameon=False,
        borderaxespad=0,
        handlelength=1.25,
        handletextpad=0.45,
        columnspacing=1.05,
        labelspacing=0.48,
    )
    return figure, ax


def render_facility_schematic(
    facility: Facility,
    *,
    width_inches: float | None = None,
    monochrome: bool = False,
    detailed: bool = False,
) -> tuple[Figure, Axes]:
    """Draw a landscape topology map, or the portrait detail with `detailed=True`."""
    if detailed:
        return _render_detailed_schematic(
            facility,
            width_inches=3.5 if width_inches is None else width_inches,
            monochrome=monochrome,
        )
    width = 3.25 if width_inches is None else width_inches
    if not isfinite(width) or width <= 0.12:
        raise ValueError("figure width must exceed the combined 0.12-inch side margins")
    _, _, _, north = facility.workspace.bounds

    def turn(x: float, y: float) -> tuple[float, float]:
        return north - y, x

    def area(geometry, color, gid, *, border="none"):
        _polygon(ax, rotate(geometry, 90, origin=(north / 2, north / 2)), color, gid, border=border)

    def lines(segments, color, weight, gid, *, style: LineStyleType = "solid", layer=3):
        collection = LineCollection(
            [[turn(*a), turn(*b)] for a, b in segments],
            colors=color,
            linewidths=weight,
            linestyles=style,
            zorder=layer,
            capstyle="round",
        )
        collection.set_gid(gid)
        ax.add_collection(collection)

    bounds = rotate(facility.workspace, 90, origin=(north / 2, north / 2)).bounds
    left, bottom, right, top = bounds
    map_width = width - 0.12
    map_height = map_width * (top - bottom) / (right - left)
    height = map_height + 0.27
    figure = Figure(figsize=(width, height), facecolor="white")
    FigureCanvasAgg(figure)
    ax = figure.add_axes((0.06 / width, 0.21 / height, map_width / width, map_height / height))
    ax.set(xlim=(left, right), ylim=(bottom, top), aspect="equal")
    ax.set_axis_off()
    font = FontProperties(fname=findfont(FontProperties(family=_SERIF)), size=7.5)
    primary, bypass, pedestrian, bottleneck, parking = (
        ("#232323", "#737373", "#545454", "#3d3d3d", "#b1b1b1")
        if monochrome
        else ("#183f65", "#578ac3", "#a94f0d", "#81479b", "#a8bda8")
    )

    area(facility.workspace, "white", "facility-perimeter", border="#767676")
    ax.patches[0].set_clip_on(False)
    routes, perimeter = [], []
    for pair in facility.paired_lanes:
        x0, y0, x1, y1 = pair.corridor.bounds
        if x1 - x0 > y1 - y0:
            centre = (y0 + y1) / 2
            segment = ((x0, centre), (x1, centre))
        else:
            centre = (x0 + x1) / 2
            segment = ((centre, y0), (centre, y1))
        (perimeter if pair.infrastructure == "bypass" else routes).append(segment)

    lines(routes, primary, 1.12, "primary-robot-routes")
    lines(perimeter, bypass, 1.38, "perimeter-bypass", style=(0, (6, 1.8)))
    graph = facility.pedestrian
    paths = dict.fromkeys(
        tuple(sorted((graph.vertices[e.source].position, graph.vertices[e.destination].position)))
        for e in graph.edges
    )
    lines(paths, pedestrian, 0.92, "pedestrian-paths", style=(0, (2.4, 1.8)), layer=4)
    robot = facility.robot
    throat = tuple(robot.vertices[name].position for name in facility.passage.entrances)
    primary_network = MultiLineString(routes)
    approaches = [
        (port, nearest_points(primary_network, Point(port))[0].coords[0]) for port in throat
    ]
    lines(approaches, primary, 1.12, "narrow-approaches")
    lines([throat], bottleneck, 2.4, "narrow-passage", layer=5)

    # Average the graph's opposing access lanes into one stem at each service point.
    access = {}
    for edge in robot.edges:
        if edge.infrastructure in {"dock_access", "buffer_entry_access", "buffer_exit_access"}:
            source, target = robot.vertices[edge.source], robot.vertices[edge.destination]
            portal, port = (source, target) if source.waiting else (target, source)
            access.setdefault(portal.identifier, set()).add(port.position)

    network = MultiLineString(routes + perimeter)

    def access_stem(portals):
        positions = [robot.vertices[name].position for name in portals]
        ports = set().union(*(access[name] for name in portals))
        centre = Point(mean(x for x, _ in ports), mean(y for _, y in ports))
        return nearest_points(network, centre)[0].coords[0], (
            mean(x for x, _ in positions),
            mean(y for _, y in positions),
        )

    stems = []
    for station in facility.destinations:
        area(station.footprint, "#f3f3f0", f"destination-{station.identifier}", border="#808080")
        x, y = turn(*station.reference)
        station_label = (
            station.identifier if station.identifier in {"A", "B", "C", "D"} else station.name
        )
        if station.identifier in {"receiving", "dispatch", "break_room", "staff_entrance"}:
            sx0, _, sx1, _ = station.footprint.bounds
            y = sx0 - 1.9 if station.identifier in {"receiving", "dispatch"} else sx1 + 1.9
        ax.text(
            x,
            y,
            station_label,
            fontproperties=font,
            color=_INK,
            ha="center",
            va="center",
            zorder=8,
            gid=f"label-{station.identifier}",
        )
        if station.docks:
            stems.append(access_stem(station.docks))
    for buffer in facility.buffers:
        area(buffer.region, parking, f"parking-{buffer.identifier}", border="#678170")
        stems.append(access_stem((buffer.entrance, buffer.exit)))
    lines(stems, primary, 0.55, "resource-access", layer=2)

    for crossing in facility.crossings:
        centre = crossing.region.centroid
        ax.plot(
            *turn(centre.x, centre.y),
            marker="D",
            markersize=4.3,
            markerfacecolor="none",
            markeredgecolor=_INK,
            markeredgewidth=0.74,
            linestyle="none",
            gid=f"crossing-{crossing.identifier}",
            zorder=6,
        )

    def label(text, x, y, color):
        ax.text(
            x,
            y,
            text,
            fontproperties=font,
            color=color,
            ha="center",
            va="center",
            linespacing=0.94,
            zorder=8,
        )

    span = right - left
    label("Perimeter bypass", left + 0.42 * span, top - 6, bypass)
    label("Pedestrian\nspine", left + 0.805 * span, bottom + 35, pedestrian)
    passage_x, passage_y = turn(
        facility.passage.region.centroid.x, facility.passage.region.centroid.y
    )
    label("Narrow\npassage", passage_x - 7.2, passage_y + 5.1, bottleneck)
    scale_x, scale_y = left + 0.36 * span, bottom + 6.3
    ax.plot(
        [scale_x, scale_x + 10],
        [scale_y, scale_y],
        color=_INK,
        linewidth=0.65,
        marker="|",
        markersize=3.3,
        markeredgewidth=0.58,
        gid="metric-scale",
    )
    ax.annotate(
        "10 m",
        (scale_x + 10, scale_y),
        xytext=(4, 0),
        textcoords="offset points",
        va="center",
        color=_INK,
        fontproperties=font,
    )
    figure.legend(
        handles=[
            Line2D([], [], color=primary, linewidth=1.12, label="Robot routes"),
            Line2D(
                [],
                [],
                color=_INK,
                marker="D",
                markersize=4.3,
                markerfacecolor="none",
                linestyle="none",
                label="Shared crossing",
            ),
            Patch(facecolor=parking, edgecolor="#678170", linewidth=0.55, label="Parking buffer"),
        ],
        loc="lower center",
        bbox_to_anchor=(0.5, 0.055 / height),
        ncols=3,
        prop=font,
        frameon=False,
        borderaxespad=0,
        handlelength=1.3,
        handletextpad=0.4,
        columnspacing=1.15,
    )
    return figure, ax


def main() -> None:
    """Write publication files in the requested output directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/publication-figures"))
    parser.add_argument("--appendix", action="store_true", help="render the detailed schematic")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    facility = build_facility()
    with rc_context({"pdf.fonttype": 42, "pdf.use14corefonts": False}):
        figure, _ = render_facility_schematic(facility, detailed=args.appendix)
        stem = "facility-schematic-appendix" if args.appendix else "facility-schematic"
        figure.savefig(args.output_dir / f"{stem}.pdf")
        figure.savefig(args.output_dir / f"{stem}.png", dpi=600)


if __name__ == "__main__":
    main()
