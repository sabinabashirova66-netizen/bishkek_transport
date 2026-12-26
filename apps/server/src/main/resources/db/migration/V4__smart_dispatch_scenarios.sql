INSERT INTO public.scenarios VALUES (
    'smart-dispatch-transfer',
    'Умная диспетчеризация · защита донора, возврат и окно пика',
    'Учебная симуляция на геометрии OpenStreetMap с защитой интервала и загрузки донора, автовозвратом переведённого автобуса, фильтром волны салона и контролем ETA до спада пика.',
    '{"status": "illustrative", "version": "smart-dispatch-v1", "route_id": "route-31u-training", "capacity": 35, "demand_passengers_per_hour": 120, "cycle_minutes": 12, "active_vehicles": 4, "reserve_vehicles": 1, "planning_load_ratio": 0.85, "traffic_jitter_seconds": 0, "alternating_delay_seconds": 0, "door_counter_failure": false, "observation_mode": "door", "fare_miss_rate": 0, "reserve_constraints": null, "peak_end_second": 3600, "cabin_wave_drop_ratio": 0.35, "transfer": {"destination_route_id": "route-32u-training", "stop_id": "stop-vitebskaya", "minimum_source_vehicles": 2, "destination_vehicles": 2, "destination_cycle_minutes": 16, "destination_demand": 520, "max_donor_headway_seconds": 300, "max_donor_load_ratio": 0.75, "return_after_normal_trips": 2, "return_on_donor_overload": true, "destination_reserve_vehicles": 0}}',
    'route-31u-training'
) ON CONFLICT DO NOTHING;
