# config.py

# Time parameters
SIM_DAYS = 50
DEFAULT_SEED = 42

# Quantities are units per supplier delivery; intervals are days.
SUPPLIER_ALPHA_QUANTITY = 15
SUPPLIER_ALPHA_INTERVAL = 3
SUPPLIER_BETA_QUANTITY = 30
SUPPLIER_BETA_INTERVAL = 7
PRODUCTION_DAYS_PER_UNIT = 0.05

# Exponential demand interarrival time and triangular order size.
DEMAND_MEAN_INTERVAL_DAYS = 2.0
DEMAND_MIN_UNITS = 10
DEMAND_MODE_UNITS = 18
DEMAND_MAX_UNITS = 25

# Initial inventory parameters
RM_INIT = 80      
FG_INIT = 40      

# Distribution center parameters
SAFETY_STOCK = 60 
MAX_CAPACITY = 100
TRUCK_CAPACITY = 60

# Disaster parameters (Resilience)
DISASTER_START = 15
DISASTER_DURATION = 10

# Financial & Service Level Parameters (NEW)
COST_PER_LOST_SALE = 100
SLA_MAX_DAYS = 3
PENALTY_COST = 10000
EXPEDITE_SHIPPING_COST = 2000
