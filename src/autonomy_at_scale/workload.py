"""Policy-independent offered-workload diagnostics for the commissioning fixture."""

from __future__ import annotations

from math import fsum, isfinite
from typing import Protocol

from autonomy_at_scale.centralized_scenario import FLOWS


class DistanceCatalogue(Protocol):
    def distance(self, source: str, destination: str, /) -> float: ...


def offered_transport_load(
    arrival_rate: float, mean_robot_seconds: float, robot_count: int
) -> float:
    """Apply rho_R=lambda E[B_R]/N to a supplied nominal demand estimate."""
    if (
        not isfinite(arrival_rate)
        or arrival_rate < 0
        or not isfinite(mean_robot_seconds)
        or mean_robot_seconds < 0
        or robot_count <= 0
    ):
        raise ValueError("invalid offered transport workload inputs")
    return arrival_rate * mean_robot_seconds / robot_count


def offered_processing_load(
    arrival_rate: float,
    mean_operations_per_order: float,
    mean_service_seconds: float,
    capacity: int,
) -> float:
    """Apply rho_w=lambda E[B_w]/c for ex ante operation demand at one station."""
    if (
        not isfinite(arrival_rate)
        or arrival_rate < 0
        or not isfinite(mean_operations_per_order)
        or mean_operations_per_order < 0
        or not isfinite(mean_service_seconds)
        or mean_service_seconds < 0
        or capacity <= 0
    ):
        raise ValueError("invalid offered processing workload inputs")
    return arrival_rate * mean_operations_per_order * mean_service_seconds / capacity


def offered_workload(
    arrival_rate: float,
    *,
    catalogue: DistanceCatalogue,
    robot_count: int = 5,
    robot_speed: float = 1.5,
    operation_mean: float = 12.0,
    operation_capacity: int = 1,
    pickup_mean: float = 2.0,
    dropoff_mean: float = 2.0,
) -> dict[str, object]:
    """Return offered loads for the six equally used one-leg, one-operation templates.

    The unloaded reposition reference is zero: the six nominal flows form a
    closed chain, so an ideal robot handed the next flow starts at its pickup
    dock. This is a transparent lower-bound convention, not a policy prediction.
    Parking activity is omitted because its amount depends on assignment and
    parking policy and has no unique ex ante value.
    """
    values = (arrival_rate, robot_speed, operation_mean, pickup_mean, dropoff_mean)
    if any(not isfinite(value) or value < 0 for value in values):
        raise ValueError("workload inputs must be finite and nonnegative")
    if arrival_rate <= 0 or robot_speed <= 0 or operation_mean <= 0:
        raise ValueError("arrival rate and service/speed values must be positive")
    if robot_count <= 0 or operation_capacity <= 0:
        raise ValueError("capacities must be positive")
    distances = [catalogue.distance(source, destination) for source, destination in FLOWS]
    mean_loaded_distance = fsum(distances) / len(distances)
    loaded_s = mean_loaded_distance / robot_speed
    handling_s = pickup_mean + dropoff_mean
    unloaded_s = 0.0
    per_order = loaded_s + handling_s + unloaded_s
    station_names = tuple(destination for _, destination in FLOWS)
    per_station = offered_processing_load(
        arrival_rate, 1 / len(station_names), operation_mean, operation_capacity
    )
    return {
        "stationary_arrival_rate_per_s": arrival_rate,
        "stationary_arrivals_per_hour": 3600 * arrival_rate,
        "template_count": len(FLOWS),
        "template_probability": 1 / len(FLOWS),
        "mean_loaded_distance_m": mean_loaded_distance,
        "mean_loaded_travel_s": loaded_s,
        "mean_unloaded_reference_s": unloaded_s,
        "mean_pickup_dropoff_s": handling_s,
        "mean_robot_service_lower_bound_s_per_order": loaded_s + handling_s,
        "offered_robot_load_per_robot": offered_transport_load(
            arrival_rate, per_order, robot_count
        ),
        "stations": {
            name: {
                "operations_per_order": 1 / len(station_names),
                "mean_processing_s_per_order": operation_mean / len(station_names),
                "capacity": operation_capacity,
                "offered_load": per_station,
            }
            for name in station_names
        },
        "maximum_station_offered_load": per_station,
    }
