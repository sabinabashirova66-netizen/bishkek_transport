
CREATE TABLE public.alerts (
    id character varying(80) NOT NULL,
    run_id character varying(80) NOT NULL,
    kind character varying(40) NOT NULL,
    severity character varying(40) NOT NULL,
    message text NOT NULL,
    evidence_ids json NOT NULL,
    occurred_at timestamp with time zone NOT NULL
);

CREATE TABLE public.approved_turnbacks (
    direction_id character varying(80) NOT NULL,
    stop_id character varying(80) NOT NULL,
    constraints json NOT NULL
);

CREATE TABLE public.comparison_runs (
    comparison_id character varying(80) NOT NULL,
    run_id character varying(80) NOT NULL
);

CREATE TABLE public.comparisons (
    id character varying(80) NOT NULL,
    scenario_id character varying(80) NOT NULL,
    seed bigint NOT NULL,
    manifest_hash character varying(80) NOT NULL,
    created_at timestamp with time zone NOT NULL
);

CREATE TABLE public.decisions (
    id character varying(80) NOT NULL,
    run_id character varying(80) NOT NULL,
    recommendation_id character varying(80) NOT NULL,
    idempotency_key character varying(200) NOT NULL,
    choice character varying(40) NOT NULL,
    reason text,
    actor character varying(200) NOT NULL,
    decided_at timestamp with time zone NOT NULL,
    command json,
    execution_status character varying(40) NOT NULL,
    CONSTRAINT ck_decisions_choice CHECK (((choice)::text = ANY ((ARRAY['accept'::character varying, 'reject'::character varying])::text[]))),
    CONSTRAINT ck_decisions_execution_status CHECK (((execution_status)::text = ANY ((ARRAY['not_applicable'::character varying, 'pending'::character varying, 'applied'::character varying, 'failed'::character varying])::text[])))
);

CREATE TABLE public.demand_estimates (
    id character varying(80) NOT NULL,
    run_id character varying(80) NOT NULL,
    direction_id character varying(80) NOT NULL,
    stop_id character varying(80) NOT NULL,
    window_start timestamp with time zone NOT NULL,
    window_end timestamp with time zone NOT NULL,
    passengers_per_hour double precision,
    lower double precision,
    upper double precision,
    sample_count integer NOT NULL,
    basis text NOT NULL,
    confidence character varying(40) NOT NULL,
    censored boolean NOT NULL,
    CONSTRAINT ck_demand_estimates_lower CHECK ((lower >= (0)::double precision)),
    CONSTRAINT ck_demand_estimates_lower_contains_value CHECK ((lower <= passengers_per_hour)),
    CONSTRAINT ck_demand_estimates_passengers_per_hour CHECK ((passengers_per_hour >= (0)::double precision)),
    CONSTRAINT ck_demand_estimates_sample_count CHECK ((sample_count >= 0)),
    CONSTRAINT ck_demand_estimates_upper CHECK ((upper >= lower)),
    CONSTRAINT ck_demand_estimates_upper_contains_value CHECK ((upper >= passengers_per_hour)),
    CONSTRAINT ck_demand_estimates_window_end CHECK ((window_end > window_start))
);

CREATE TABLE public.directions (
    id character varying(80) NOT NULL,
    route_id character varying(80) NOT NULL,
    geometry json
);

CREATE TABLE public.experiment_groups (
    id character varying(80) NOT NULL,
    request_key character varying(200) NOT NULL,
    inputs json NOT NULL,
    run_ids json NOT NULL,
    comparison json
);

CREATE TABLE public.load_observations (
    id character varying(80) NOT NULL,
    trip_id character varying(80) NOT NULL,
    stop_id character varying(80) NOT NULL,
    observed_at timestamp with time zone NOT NULL,
    load integer,
    capacity integer NOT NULL,
    status character varying(40) NOT NULL,
    quality character varying(40) NOT NULL,
    source character varying(80) NOT NULL,
    CONSTRAINT ck_load_observations_capacity CHECK ((capacity > 0)),
    CONSTRAINT ck_load_observations_load CHECK (((load IS NULL) OR ((load >= 0) AND (load <= capacity)))),
    CONSTRAINT ck_load_observations_status_availability CHECK (((((status)::text = 'unavailable'::text) AND (load IS NULL)) OR (((status)::text = ANY ((ARRAY['measured'::character varying, 'estimated'::character varying])::text[])) AND (load IS NOT NULL))))
);

CREATE TABLE public.networks (
    id character varying(80) NOT NULL,
    attribution text NOT NULL
);

CREATE TABLE public.recommendations (
    id character varying(80) NOT NULL,
    run_id character varying(80) NOT NULL,
    kind character varying(40) NOT NULL,
    status character varying(40) NOT NULL,
    reason text NOT NULL,
    evidence_ids json NOT NULL,
    forecast json,
    constraints json NOT NULL,
    unavailable_reason text,
    calculation_version character varying(80) NOT NULL,
    expires_at timestamp with time zone NOT NULL
);

CREATE TABLE public.road_segments (
    id character varying(80) NOT NULL,
    network_id character varying(80) NOT NULL,
    geometry json NOT NULL,
    provenance character varying(40) NOT NULL,
    constraints json NOT NULL,
    CONSTRAINT ck_road_segments_provenance CHECK (((provenance)::text = ANY ((ARRAY['verified'::character varying, 'scenario'::character varying])::text[])))
);

CREATE TABLE public.route_stops (
    direction_id character varying(80) NOT NULL,
    sequence integer NOT NULL,
    stop_id character varying(80) NOT NULL,
    CONSTRAINT ck_route_stops_sequence CHECK ((sequence >= 0))
);

CREATE TABLE public.routes (
    id character varying(80) NOT NULL,
    network_id character varying(80) NOT NULL,
    name character varying(200) NOT NULL,
    provenance character varying(40) NOT NULL,
    CONSTRAINT ck_routes_provenance CHECK (((provenance)::text = ANY ((ARRAY['verified'::character varying, 'scenario'::character varying])::text[])))
);

CREATE TABLE public.run_events (
    run_id character varying(80) NOT NULL,
    sequence bigint NOT NULL,
    occurred_at timestamp with time zone NOT NULL,
    kind character varying(40) NOT NULL,
    payload json NOT NULL,
    CONSTRAINT ck_run_events_sequence CHECK ((sequence > 0))
);

CREATE TABLE public.run_metrics (
    run_id character varying(80) NOT NULL,
    completed_at timestamp with time zone NOT NULL,
    mean_wait_minutes double precision NOT NULL,
    p90_wait_minutes double precision NOT NULL,
    missed_first_boarding_ratio double precision NOT NULL,
    passenger_wait_minutes double precision NOT NULL,
    overloaded_trip_count integer NOT NULL,
    mean_headway_minutes double precision NOT NULL,
    p95_headway_minutes double precision NOT NULL,
    bus_hours double precision NOT NULL,
    decision_rejection_count integer NOT NULL,
    CONSTRAINT ck_run_metrics_missed_first_boarding_ratio CHECK (((missed_first_boarding_ratio >= (0)::double precision) AND (missed_first_boarding_ratio <= (1)::double precision)))
);

CREATE TABLE public.runs (
    id character varying(80) NOT NULL,
    scenario_id character varying(80) NOT NULL,
    policy character varying(40) NOT NULL,
    seed bigint NOT NULL,
    status character varying(40) NOT NULL,
    created_at timestamp with time zone NOT NULL,
    simulation_time timestamp with time zone,
    model_version character varying(80) NOT NULL,
    config_version character varying(80) NOT NULL,
    manifest_hash character varying(80),
    parameters json NOT NULL,
    speed double precision NOT NULL,
    run_mode character varying(16) DEFAULT 'manual'::character varying NOT NULL,
    executed_policy character varying(32),
    experiment_group_id character varying(80),
    demand_estimates json,
    CONSTRAINT ck_runs_policy CHECK (((policy)::text = ANY ((ARRAY['FIXED'::character varying, 'HEADWAY'::character varying, 'CAPACITY_AWARE'::character varying])::text[]))),
    CONSTRAINT ck_runs_speed CHECK ((speed > (0)::double precision)),
    CONSTRAINT ck_runs_status CHECK (((status)::text = ANY ((ARRAY['created'::character varying, 'running'::character varying, 'paused'::character varying, 'completed'::character varying, 'failed'::character varying])::text[])))
);

CREATE TABLE public.scenarios (
    id character varying(80) NOT NULL,
    title character varying(200) NOT NULL,
    description character varying(500) NOT NULL,
    config json NOT NULL,
    route_id character varying(80)
);

CREATE TABLE public.sensor_events (
    id character varying(80) NOT NULL,
    trip_id character varying(80) NOT NULL,
    stop_id character varying(80) NOT NULL,
    occurred_at timestamp with time zone NOT NULL,
    kind character varying(40) NOT NULL,
    count integer NOT NULL,
    source character varying(80) NOT NULL,
    quality character varying(40) NOT NULL,
    CONSTRAINT ck_sensor_events_count CHECK ((count >= 0)),
    CONSTRAINT ck_sensor_events_kind CHECK (((kind)::text = ANY ((ARRAY['BOARD'::character varying, 'ALIGHT'::character varying])::text[])))
);

CREATE TABLE public.stops (
    id character varying(80) NOT NULL,
    network_id character varying(80) NOT NULL,
    name character varying(200) NOT NULL,
    longitude double precision NOT NULL,
    latitude double precision NOT NULL,
    provenance character varying(40) NOT NULL,
    CONSTRAINT ck_stops_latitude CHECK (((latitude >= ('-90'::integer)::double precision) AND (latitude <= (90)::double precision))),
    CONSTRAINT ck_stops_longitude CHECK (((longitude >= ('-180'::integer)::double precision) AND (longitude <= (180)::double precision))),
    CONSTRAINT ck_stops_provenance CHECK (((provenance)::text = ANY ((ARRAY['verified'::character varying, 'scenario'::character varying])::text[])))
);

CREATE TABLE public.telemetry_points (
    id character varying(80) NOT NULL,
    vehicle_id character varying(80) NOT NULL,
    trip_id character varying(80),
    observed_at timestamp with time zone NOT NULL,
    longitude double precision NOT NULL,
    latitude double precision NOT NULL,
    accuracy_m double precision,
    source character varying(80) NOT NULL,
    quality character varying(40) NOT NULL,
    CONSTRAINT ck_telemetry_points_accuracy_m CHECK (((accuracy_m IS NULL) OR (accuracy_m >= (0)::double precision))),
    CONSTRAINT ck_telemetry_points_latitude CHECK (((latitude >= ('-90'::integer)::double precision) AND (latitude <= (90)::double precision))),
    CONSTRAINT ck_telemetry_points_longitude CHECK (((longitude >= ('-180'::integer)::double precision) AND (longitude <= (180)::double precision)))
);

CREATE TABLE public.trips (
    id character varying(80) NOT NULL,
    run_id character varying(80) NOT NULL,
    vehicle_id character varying(80) NOT NULL,
    direction_id character varying(80) NOT NULL,
    start_stop_id character varying(80) NOT NULL,
    end_stop_id character varying(80) NOT NULL,
    starts_at timestamp with time zone NOT NULL,
    ends_at timestamp with time zone,
    CONSTRAINT ck_trips_ends_at CHECK (((ends_at IS NULL) OR (ends_at >= starts_at)))
);

CREATE TABLE public.vehicles (
    id character varying(80) NOT NULL,
    run_id character varying(80) NOT NULL,
    capacity integer NOT NULL,
    kind character varying(40) NOT NULL,
    readiness character varying(40) NOT NULL,
    depot character varying(200),
    constraints json NOT NULL,
    CONSTRAINT ck_vehicles_capacity CHECK ((capacity > 0))
);

ALTER TABLE ONLY public.alerts
    ADD CONSTRAINT alerts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.approved_turnbacks
    ADD CONSTRAINT approved_turnbacks_pkey PRIMARY KEY (direction_id, stop_id);

ALTER TABLE ONLY public.comparison_runs
    ADD CONSTRAINT comparison_runs_pkey PRIMARY KEY (comparison_id, run_id);

ALTER TABLE ONLY public.comparisons
    ADD CONSTRAINT comparisons_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.decisions
    ADD CONSTRAINT decisions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.demand_estimates
    ADD CONSTRAINT demand_estimates_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.directions
    ADD CONSTRAINT directions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.experiment_groups
    ADD CONSTRAINT experiment_groups_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.experiment_groups
    ADD CONSTRAINT experiment_groups_request_key_key UNIQUE (request_key);

ALTER TABLE ONLY public.load_observations
    ADD CONSTRAINT load_observations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.networks
    ADD CONSTRAINT networks_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.recommendations
    ADD CONSTRAINT recommendations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.road_segments
    ADD CONSTRAINT road_segments_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.route_stops
    ADD CONSTRAINT route_stops_pkey PRIMARY KEY (direction_id, sequence);

ALTER TABLE ONLY public.routes
    ADD CONSTRAINT routes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.run_events
    ADD CONSTRAINT run_events_pkey PRIMARY KEY (run_id, sequence);

ALTER TABLE ONLY public.run_metrics
    ADD CONSTRAINT run_metrics_pkey PRIMARY KEY (run_id);

ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.scenarios
    ADD CONSTRAINT scenarios_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.sensor_events
    ADD CONSTRAINT sensor_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.stops
    ADD CONSTRAINT stops_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.telemetry_points
    ADD CONSTRAINT telemetry_points_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.trips
    ADD CONSTRAINT trips_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.decisions
    ADD CONSTRAINT uq_decisions_recommendation_id UNIQUE (recommendation_id);

ALTER TABLE ONLY public.decisions
    ADD CONSTRAINT uq_decisions_run_id_idempotency_key UNIQUE (run_id, idempotency_key);

ALTER TABLE ONLY public.recommendations
    ADD CONSTRAINT uq_recommendations_run_id_id UNIQUE (run_id, id);

ALTER TABLE ONLY public.vehicles
    ADD CONSTRAINT vehicles_pkey PRIMARY KEY (id);

CREATE INDEX ix_runs_catalog_order ON public.runs USING btree (created_at, id);

CREATE INDEX ix_runs_experiment_group_id ON public.runs USING btree (experiment_group_id);

ALTER TABLE ONLY public.alerts
    ADD CONSTRAINT alerts_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id);

ALTER TABLE ONLY public.approved_turnbacks
    ADD CONSTRAINT approved_turnbacks_direction_id_fkey FOREIGN KEY (direction_id) REFERENCES public.directions(id);

ALTER TABLE ONLY public.approved_turnbacks
    ADD CONSTRAINT approved_turnbacks_stop_id_fkey FOREIGN KEY (stop_id) REFERENCES public.stops(id);

ALTER TABLE ONLY public.comparison_runs
    ADD CONSTRAINT comparison_runs_comparison_id_fkey FOREIGN KEY (comparison_id) REFERENCES public.comparisons(id);

ALTER TABLE ONLY public.comparison_runs
    ADD CONSTRAINT comparison_runs_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.run_metrics(run_id);

ALTER TABLE ONLY public.comparisons
    ADD CONSTRAINT comparisons_scenario_id_fkey FOREIGN KEY (scenario_id) REFERENCES public.scenarios(id);

ALTER TABLE ONLY public.decisions
    ADD CONSTRAINT decisions_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id);

ALTER TABLE ONLY public.decisions
    ADD CONSTRAINT decisions_run_id_recommendation_id_fkey FOREIGN KEY (run_id, recommendation_id) REFERENCES public.recommendations(run_id, id);

ALTER TABLE ONLY public.demand_estimates
    ADD CONSTRAINT demand_estimates_direction_id_fkey FOREIGN KEY (direction_id) REFERENCES public.directions(id);

ALTER TABLE ONLY public.demand_estimates
    ADD CONSTRAINT demand_estimates_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id);

ALTER TABLE ONLY public.demand_estimates
    ADD CONSTRAINT demand_estimates_stop_id_fkey FOREIGN KEY (stop_id) REFERENCES public.stops(id);

ALTER TABLE ONLY public.directions
    ADD CONSTRAINT directions_route_id_fkey FOREIGN KEY (route_id) REFERENCES public.routes(id);

ALTER TABLE ONLY public.scenarios
    ADD CONSTRAINT fk_scenarios_route_id_routes FOREIGN KEY (route_id) REFERENCES public.routes(id);

ALTER TABLE ONLY public.load_observations
    ADD CONSTRAINT load_observations_stop_id_fkey FOREIGN KEY (stop_id) REFERENCES public.stops(id);

ALTER TABLE ONLY public.load_observations
    ADD CONSTRAINT load_observations_trip_id_fkey FOREIGN KEY (trip_id) REFERENCES public.trips(id);

ALTER TABLE ONLY public.recommendations
    ADD CONSTRAINT recommendations_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id);

ALTER TABLE ONLY public.road_segments
    ADD CONSTRAINT road_segments_network_id_fkey FOREIGN KEY (network_id) REFERENCES public.networks(id);

ALTER TABLE ONLY public.route_stops
    ADD CONSTRAINT route_stops_direction_id_fkey FOREIGN KEY (direction_id) REFERENCES public.directions(id);

ALTER TABLE ONLY public.route_stops
    ADD CONSTRAINT route_stops_stop_id_fkey FOREIGN KEY (stop_id) REFERENCES public.stops(id);

ALTER TABLE ONLY public.routes
    ADD CONSTRAINT routes_network_id_fkey FOREIGN KEY (network_id) REFERENCES public.networks(id);

ALTER TABLE ONLY public.run_events
    ADD CONSTRAINT run_events_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id);

ALTER TABLE ONLY public.run_metrics
    ADD CONSTRAINT run_metrics_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id);

ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_scenario_id_fkey FOREIGN KEY (scenario_id) REFERENCES public.scenarios(id);

ALTER TABLE ONLY public.sensor_events
    ADD CONSTRAINT sensor_events_stop_id_fkey FOREIGN KEY (stop_id) REFERENCES public.stops(id);

ALTER TABLE ONLY public.sensor_events
    ADD CONSTRAINT sensor_events_trip_id_fkey FOREIGN KEY (trip_id) REFERENCES public.trips(id);

ALTER TABLE ONLY public.stops
    ADD CONSTRAINT stops_network_id_fkey FOREIGN KEY (network_id) REFERENCES public.networks(id);

ALTER TABLE ONLY public.telemetry_points
    ADD CONSTRAINT telemetry_points_trip_id_fkey FOREIGN KEY (trip_id) REFERENCES public.trips(id);

ALTER TABLE ONLY public.telemetry_points
    ADD CONSTRAINT telemetry_points_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.vehicles(id);

ALTER TABLE ONLY public.trips
    ADD CONSTRAINT trips_direction_id_fkey FOREIGN KEY (direction_id) REFERENCES public.directions(id);

ALTER TABLE ONLY public.trips
    ADD CONSTRAINT trips_end_stop_id_fkey FOREIGN KEY (end_stop_id) REFERENCES public.stops(id);

ALTER TABLE ONLY public.trips
    ADD CONSTRAINT trips_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id);

ALTER TABLE ONLY public.trips
    ADD CONSTRAINT trips_start_stop_id_fkey FOREIGN KEY (start_stop_id) REFERENCES public.stops(id);

ALTER TABLE ONLY public.trips
    ADD CONSTRAINT trips_vehicle_id_fkey FOREIGN KEY (vehicle_id) REFERENCES public.vehicles(id);

ALTER TABLE ONLY public.vehicles
    ADD CONSTRAINT vehicles_run_id_fkey FOREIGN KEY (run_id) REFERENCES public.runs(id);
