# digital_twin/models.py
import simpy
import random
import math
from .telemetry import log_event


def _whole_units(value, name, minimum=0):
    """Validate indivisible units without silently rounding an action."""
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < minimum or value != int(value)):
        raise ValueError(f"{name} must be a finite whole number >= {minimum}.")
    return int(value)


class Supplier:
    """Deliver rate units per arrival using a dedicated random stream.

    The nominal interval is the mode, with bounds interval-1 and interval+2.
    A zero rate suspends quantities, not the sampled arrival schedule.
    """

    def __init__(self, env, name, rate, interval, rm_inv, fg_inv, dc_inv, *, rng=None):
        if not math.isfinite(interval) or interval <= 1:
            raise ValueError("Supplier interval must exceed one day.")
        self.env, self.name, self.rate, self.interval = env, name, rate, interval
        self.rm_inv, self.fg_inv, self.dc_inv = rm_inv, fg_inv, dc_inv
        self.rng = rng if rng is not None else random.Random()
        self.env.process(self.deliver())

    @property
    def rate(self):
        return self._rate

    @rate.setter
    def rate(self, value):
        self._rate = _whole_units(value, "Supplier delivery quantity")

    def deliver(self):
        while True:
            delivery_time = self.rng.triangular(
                low=self.interval - 1, high=self.interval + 2, mode=self.interval,
            )
            yield self.env.timeout(delivery_time)
            quantity = self.rate
            if quantity > 0:
                yield self.rm_inv.put(quantity)
            log_event(self.env.now, f"Delivery Supplier {self.name}", quantity,
                      self.rm_inv.level, self.fg_inv.level, self.dc_inv.level)

class Manufacturer:
    """Batch production with pause-and-resume breakdowns and no process scrap.

    One raw-material unit becomes one finished unit. A batch uses all available
    raw material, or waits for one unit when empty, as in the original model.
    Processing takes `unit_time` days per unit. An interrupted batch preserves
    both its material and completed work; no processing occurs while DOWN.
    """

    def __init__(self, env, name, unit_time, rm_inv, fg_inv, dc_inv):
        if not math.isfinite(unit_time) or unit_time <= 0:
            raise ValueError("unit_time must be a finite, positive number of days per unit.")
        self.env, self.name, self.unit_time = env, name, unit_time
        self.rm_inv, self.fg_inv, self.dc_inv = rm_inv, fg_inv, dc_inv
        self.is_broken = False
        self.wip_units = 0
        self._remaining_processing_days = 0.0
        self._processing_started_at = None
        self._batch_has_started = False
        self._repair_complete = None
        self.state = "STARVED"
        self._created_at = self._state_since = env.now
        self._state_days = dict.fromkeys(("PRODUCING", "STARVED", "DOWN", "BLOCKED"), 0.0)
        self._log_event("Factory Created")
        self.action = env.process(self.produce())

    @property
    def remaining_processing_days(self):
        """Return unfinished processing time, including progress since the last event."""
        elapsed = 0 if self._processing_started_at is None else self.env.now - self._processing_started_at
        return max(0.0, self._remaining_processing_days - elapsed)

    @property
    def total_idle_time(self):
        """Backward-compatible starvation time, including a currently open wait."""
        return self.get_time_metrics()["starvation_days"]

    def get_time_metrics(self):
        """Measure non-overlapping state durations through the current simulation time.

        Utilization is processing time divided by all observed time, including
        breakdowns. BLOCKED means a completed batch is waiting for FG storage.
        Reading metrics does not close intervals or mutate the simulation.
        """
        days = self._state_days.copy()
        days[self.state] += self.env.now - self._state_since
        observed = self.env.now - self._created_at
        return {
            "observed_days": observed,
            "production_days": days["PRODUCING"],
            "starvation_days": days["STARVED"],
            "breakdown_days": days["DOWN"],
            "blocked_days": days["BLOCKED"],
            "utilization_pct": 100 * days["PRODUCING"] / observed if observed else None,
        }

    def _log_event(self, event_name, quantity=0):
        log_event(self.env.now, event_name, quantity,
                  self.rm_inv.level, self.fg_inv.level, self.dc_inv.level,
                  factory_state=self.state, wip_units=self.wip_units,
                  remaining_processing_days=self.remaining_processing_days)

    def _set_state(self, state):
        if state != self.state:
            self._state_days[self.state] += self.env.now - self._state_since
            self.state, self._state_since = state, self.env.now
            self._log_event(f"Factory State: {state}")

    def start_breakdown(self):
        """Stop the process immediately; overlapping breakdowns are not supported."""
        if self.is_broken:
            raise ValueError("A factory breakdown is already active.")
        self.is_broken = True
        self._repair_complete = self.env.event()
        self._set_state("DOWN")
        self._log_event("DISRUPTION: Factory Failure")
        self.action.interrupt("factory_breakdown")

    def finish_repair(self):
        """Release the paused process without changing processing speed or stock."""
        if not self.is_broken:
            raise ValueError("Cannot repair a factory that is not broken.")
        self.is_broken = False
        if self.wip_units:
            next_state = "PRODUCING" if self.remaining_processing_days > 0 else "BLOCKED"
        else:
            next_state = "PRODUCING" if self.rm_inv.level > 0 else "STARVED"
        self._set_state(next_state)
        self._repair_complete.succeed()
        self._log_event("RECOVERY: Factory Operational")

    def _acquire_batch(self):
        if self.rm_inv.level == 0:
            self._set_state("STARVED")
            print(f"Day {self.env.now:.2f} | {self.name} is waiting for raw material.")
        units = self.rm_inv.level if self.rm_inv.level > 0 else 1
        # The context cancels an unfulfilled request if breakdown interrupts it.
        # A transfer already triggered at the same instant must still become WIP.
        with self.rm_inv.get(units) as request:
            try:
                yield request
            finally:
                if request.triggered:
                    self.wip_units = units
                    self._remaining_processing_days = units * self.unit_time
                    self._log_event("Batch Acquired", units)

    def _process_batch(self):
        self._set_state("PRODUCING")
        self._processing_started_at = self.env.now
        event_name = "Resume Production" if self._batch_has_started else "Start Production"
        self._batch_has_started = True
        self._log_event(event_name, self.wip_units)
        try:
            yield self.env.timeout(self._remaining_processing_days)
        finally:
            # Preserve progress on interruption; elapsed repair time is never added.
            self._remaining_processing_days = self.remaining_processing_days
            self._processing_started_at = None
        self._remaining_processing_days = 0.0

    def _store_batch(self):
        self._set_state("BLOCKED")
        with self.fg_inv.put(self.wip_units) as request:
            try:
                yield request
            finally:
                if request.triggered:
                    completed_units = self.wip_units
                    self.wip_units = 0
                    self._batch_has_started = False
                    self._log_event("End Production", completed_units)

    def produce(self):
        """Acquire material, process the batch, and release it to finished stock."""
        while True:
            try:
                if self.is_broken:
                    yield self._repair_complete
                if self.wip_units == 0:
                    yield from self._acquire_batch()
                if self.remaining_processing_days > 0:
                    yield from self._process_batch()
                yield from self._store_batch()
            except simpy.Interrupt as interruption:
                if interruption.cause != "factory_breakdown":
                    raise
                self._log_event("Factory Process Paused", self.wip_units)
                print(f"Day {self.env.now:.2f} | {self.name} paused with "
                      f"{self.wip_units} WIP units and "
                      f"{self.remaining_processing_days:.2f} processing days remaining.")

class DistributionCenter:
    """Apply shared truck, stock, and reserved-storage limits to all shipments.

    One request represents one truck; partly feasible requests are reduced.
    Normal shipments retain the 10-unit factory-stock trigger, one-day travel,
    and half-day review. Emergency travel is one day, or half a day expedited.
    No fleet-size or return-trip constraint is assumed.
    """

    def __init__(self, env, factory_inv, rm_inv, dc_inv, safety_stock, max_capacity, truck_capacity):
        self.env, self.factory_inv, self.rm_inv = env, factory_inv, rm_inv
        self.dc_inventory = dc_inv
        self.S = _whole_units(max_capacity, "DC operating capacity", minimum=1)
        if self.S > dc_inv.capacity or dc_inv.level > self.S:
            raise ValueError("DC stock and operating capacity must fit the physical container.")
        self.s = safety_stock
        self.truck_capacity = _whole_units(truck_capacity, "Truck capacity", minimum=1)
        self.in_transit_units = 0
        self._next_shipment_id = 1
        self.env.process(self.manage_replenishment())

    @property
    def s(self):
        return self._s

    @s.setter
    def s(self, value):
        value = _whole_units(value, "DC reorder point")
        if value > self.S:
            raise ValueError("DC reorder point cannot exceed operating capacity.")
        self._s = value

    @property
    def inventory_position(self):
        """Return on-hand stock plus units already travelling to this DC."""
        return self.dc_inventory.level + self.in_transit_units

    def manage_replenishment(self):
        while True:
            if self.inventory_position <= self.s and self.factory_inv.level >= 10:
                requested = self.S - self.inventory_position
                if requested > 0:
                    yield from self._dispatch(requested, expedited=False, emergency=False)
            yield self.env.timeout(0.5)

    def _log_shipment(self, event_name, quantity, details):
        log_event(self.env.now, event_name, quantity,
                  self.rm_inv.level, self.factory_inv.level, self.dc_inventory.level,
                  shipment_details={**details, "in_transit_units": self.in_transit_units})

    def _dispatch(self, qty, expedited, emergency, decision_id=None):
        details = {"shipment_id": self._next_shipment_id,
                   "mode": "emergency" if emergency else "normal"}
        if decision_id is not None:
            details["decision_id"] = decision_id  # Audit correlation; does not alter physical rules.
        self._next_shipment_id += 1
        try:
            requested = _whole_units(qty, "Requested shipment", minimum=1)
            if not isinstance(expedited, bool):
                raise ValueError("expedited must be a boolean.")
        except ValueError as error:
            details.update(status="rejected", requested_units=repr(qty),
                           dispatched_units=0, reason=str(error))
            self._log_shipment("Shipment Rejected", 0, details)
            return details

        available_space = max(0, self.S - self.inventory_position)
        actual = min(requested, self.truck_capacity, self.factory_inv.level, available_space)
        details.update(requested_units=requested, dispatched_units=actual, expedited=expedited)
        details["limiting_constraints"] = [
            name for name, limit in (("truck_capacity", self.truck_capacity),
                                     ("finished_goods", self.factory_inv.level),
                                     ("dc_unreserved_space", available_space))
            if limit == actual and limit < requested
        ]
        if actual <= 0:
            details.update(status="rejected", reason="No unreserved DC space or finished goods.")
            self._log_shipment("Shipment Rejected", 0, details)
            return details

        # No yield between checking, withdrawing, and reserving: simultaneous
        # requests cannot allocate the same factory stock or destination space.
        withdrawal = self.factory_inv.get(actual)
        if not withdrawal.triggered:
            withdrawal.cancel()
            details.update(status="rejected", dispatched_units=0,
                           reason="Finished stock has a prior pending request.")
            self._log_shipment("Shipment Rejected", 0, details)
            return details
        self.in_transit_units += actual
        details.update(status="accepted" if actual == requested else "reduced")
        departure = f"EMERGENCY IN TRANSIT ({actual}u)" if emergency else f"IN TRANSIT: Truck departs ({actual}u)"
        self._log_shipment(departure, actual, details)
        print(f"Day {self.env.now:.2f} | {details['mode']} truck departs with "
              f"{actual} units (requested {requested}).")
        yield self.env.timeout(0.5 if expedited else 1.0)

        # Reservation guarantees immediate acceptance for managed shipments.
        receipt = self.dc_inventory.put(actual)
        if not receipt.triggered:
            receipt.cancel()
            raise RuntimeError("Reserved DC capacity was changed outside the shipment model.")
        self.in_transit_units -= actual
        details.update(status="arrived")
        arrival = "EMERGENCY ARRIVED AT DC" if emergency else "DC: Truck arrives"
        self._log_shipment(arrival, actual, details)
        return details

    def emergency_dispatch(self, qty, expedited=False, *, decision_id=None):
        """Request one emergency truck subject to the common physical limits."""
        return (yield from self._dispatch(qty, expedited, emergency=True, decision_id=decision_id))

class Customer:
    """Serve demand from available DC stock and lose the unfulfilled remainder.

    Orders are not backlogged. Each order records requested, fulfilled, and lost
    units separately so partial sales remain visible in the service indicators.
    """
    def __init__(self, env, dc_inv, rm_inv, fg_inv, *, arrival_rng=None, quantity_rng=None,
                 mean_interval=2.0, min_units=10, mode_units=18, max_units=25):
        self.env, self.dc_inv, self.rm_inv, self.fg_inv = env, dc_inv, rm_inv, fg_inv
        if not math.isfinite(mean_interval) or mean_interval <= 0:
            raise ValueError("Demand mean interval must be positive and finite.")
        self.min_units = _whole_units(min_units, "Minimum demand", minimum=1)
        self.mode_units = _whole_units(mode_units, "Demand mode", minimum=1)
        self.max_units = _whole_units(max_units, "Maximum demand", minimum=1)
        if not self.min_units <= self.mode_units <= self.max_units:
            raise ValueError("Demand must satisfy minimum <= mode <= maximum.")
        self.mean_interval = mean_interval
        self.arrival_rng = arrival_rng if arrival_rng is not None else random.Random()
        self.quantity_rng = quantity_rng if quantity_rng is not None else random.Random()
        self.env.process(self.buy())

    def buy(self): # Buy method
        while True:
            # Exponential time has this mean; it is not bounded by two days.
            yield self.env.timeout(self.arrival_rng.expovariate(1.0 / self.mean_interval))
            # Preserve integer truncation but correct the bound/mode ordering.
            order_qty = int(self.quantity_rng.triangular(
                low=self.min_units, high=self.max_units, mode=self.mode_units,
            ))
            
            log_event(self.env.now, "Customer Demand", order_qty,
                      self.rm_inv.level, self.fg_inv.level, self.dc_inv.level)
            fulfilled_qty = min(order_qty, self.dc_inv.level)
            lost_qty = order_qty - fulfilled_qty
            if fulfilled_qty > 0:
                yield self.dc_inv.get(fulfilled_qty)
                log_event(self.env.now, "Successful Sale", fulfilled_qty,
                          self.rm_inv.level, self.fg_inv.level, self.dc_inv.level)
            if lost_qty > 0:
                log_event(self.env.now, "STOCKOUT", lost_qty,
                          self.rm_inv.level, self.fg_inv.level, self.dc_inv.level)

def factory_disaster(env, manufacturer, start_time, duration, rm_inv, fg_inv, dc_inv):
    """Schedule a breakdown and repair, preserving the existing main.py interface.

    Times are in days. The process is started at day zero in main.py, so its
    start_time delay is the breakdown day. Inventory arguments are retained for
    caller compatibility; the manufacturer records its own inventories.
    """
    if not math.isfinite(start_time) or start_time < 0:
        raise ValueError("start_time must be a finite, non-negative number of days.")
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("duration must be a finite, positive number of days.")
    yield env.timeout(start_time)
    print(f"\n--- 🚨 DAY {env.now:.2f}: FACTORY TOTAL BREAKDOWN! (Duration: {duration} days) ---")
    manufacturer.start_breakdown()
    yield env.timeout(duration)
    manufacturer.finish_repair()
    print(f"--- ✅ DAY {env.now:.2f}: Repair complete. Resuming operations. ---\n")
