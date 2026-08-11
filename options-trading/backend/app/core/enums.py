"""Enumerations for the options trading module."""

from enum import Enum


class Exchange(str, Enum):
    NSEFO = "NSEFO"
    BSEFO = "BSEFO"


class OptionType(str, Enum):
    CE = "CE"
    PE = "PE"
    FUT = "FUT"


class TransactionType(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class Product(str, Enum):
    MIS = "MIS"
    NRML = "NRML"


class StrikeSelection(str, Enum):
    NORMAL = "Normal"
    RELATIVE = "Relative"
    BOTH = "Both"


class UnderlyingType(str, Enum):
    SPOT = "Spot"
    FUTURE = "Future"


class PriceType(str, Enum):
    LTP = "LTP"
    BID_ASK = "BidAsk"
    BID_ASK_AVG = "BidAskAvg"


class TargetSLType(str, Enum):
    PREMIUM = "Premium"
    ABSOLUTE_PREMIUM = "AbsolutePremium"
    UNDERLYING = "Underlying"
    STRIKE = "Strike"
    DELTA = "Delta"
    THETA = "Theta"
    COMBINED_PROFIT = "CombinedProfit"
    COMBINED_PREMIUM = "CombinedPremium"
    ABSOLUTE_COMBINED_PREMIUM = "AbsoluteCombinedPremium"
    UNDERLYING_MOVEMENT = "UnderlyingMovement"
    LOSS_AND_UNDERLYING_RANGE = "LossAndUnderlyingRange"
    COMBINED_LOSS = "CombinedLoss"
    NONE = "None"


class OnAction(str, Enum):
    NONE = "None"
    SQOFF_CURRENT_PORTFOLIO = "SqOff_Current_Portfolio"
    SQOFF_LEG = "SqOff_Leg"
    EXECUTE_LEG = "Execute_Leg"
    SQOFF_OTHER_PORTFOLIO = "SqOff_Other_Portfolio"
    EXECUTE_OTHER_PORTFOLIO = "Execute_Other_Portfolio"
    REEXECUTE_CURRENT_PORTFOLIO = "ReExecute_Current_Portfolio"
    REEXECUTE_LEG = "ReExecuteLeg"
    REENTRY = "ReEntry"
    KEEP_LEG_RUNNING = "Keep_Leg_Running"
    SQOFF_LINKED_LEGS = "Sqoff_Linked_Legs"
    REEXECUTE_PORTFOLIO_ON_COMPLETE = "ReExecute_Portfolio_OnComplete"
    PYRAMIDING = "Pyramiding"
    REEXECUTE_PORTFOLIO_AT_ENTRY_PRICE = "ReExecute_Portfolio_AtEntryPrice"
    REEXECUTE_AT_OPPOSITE_LEG_LTP = "ReExecute_At_Opposite_Leg_LTP"
    REEXECUTE = "ReExecute"
    REEXECUTE_AT_ENTRY_PRICE = "ReExecute_At_EntryPrice"


class PortfolioExecutionMode(str, Enum):
    START_TIME = "StartTime"
    COMBINED_PREMIUM = "CombinedPremium"
    MANUAL = "Manual"
    UNDERLYING_LEVEL = "UnderlyingLevel"
    COMBINED_PREMIUM_CROSSOVER = "CombinedPremiumCrossover"


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    SL_LIMIT = "SL_LIMIT"


class OnWaitAction(str, Enum):
    NONE = "None"
    CANCEL_ORDER = "CancelOrder"
    CONVERT_TO_MARKET = "ConvertToMarket"


class LegsExecution(str, Enum):
    PARALLEL = "Parallel"
    SEQUENTIAL = "Sequential"


class OnLegFail(str, Enum):
    KEEP_PLACED_LEGS = "KeepPlacedLegs"
    EXIT_PLACED_LEGS = "ExitPlacedLegs"


class OrderSlicing(str, Enum):
    NOT_REQD = "NotReqd"
    TIME_SLICED = "TimeSliced"
    EXECUTION_MODE = "ExecutionMode"


class MonitoringType(str, Enum):
    REALTIME = "Realtime"
    MINUTE_CLOSE = "MinuteClose"
    INTERVAL = "Interval"


class GreekValueType(str, Enum):
    PREMIUM = "Premium"
    NEAREST_PREMIUM = "NearestPremium"
    DELTA = "Delta"
    IV = "IV"
    THETA = "Theta"
    NEAREST_DELTA = "NearestDelta"


class GreekSide(str, Enum):
    ITM = "ITM"
    OTM = "OTM"
    BOTH = "BOTH"


class ConditionOp(str, Enum):
    ABOVE_EQUAL = "AboveEqual"
    BELOW_EQUAL = "BelowEqual"
    NONE = "None"


class PortfolioStatus(str, Enum):
    DRAFT = "Draft"
    DISABLED = "Disabled"
    MONITORING = "Monitoring"
    EXECUTING = "Executing"
    ACTIVE = "Active"
    COMPLETED = "Completed"
    SQUARED_OFF = "SquaredOff"
    FAILED = "Failed"
    WAITING_REENTRY = "WaitingReEntry"
    RECOVERY_REQUIRED = "RecoveryRequired"


class LegStatus(str, Enum):
    IDLE = "Idle"
    PENDING = "Pending"
    WAIT_AND_TRADE = "WaitAndTrade"
    RANGE_BREAKOUT = "RangeBreakout"
    OPEN = "Open"
    PARTIAL = "Partial"
    COMPLETED = "Completed"
    CANCELLED = "Cancelled"
    REJECTED = "Rejected"
    REENTRY_WAITING = "ReEntryWaiting"


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    OPEN = "OPEN"
    COMPLETE = "COMPLETE"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    PARTIAL = "PARTIAL"


class RelativeStrike(str, Enum):
    ATM = "ATM"
    ATM_PLUS_1 = "ATM+1"
    ATM_PLUS_2 = "ATM+2"
    ATM_PLUS_3 = "ATM+3"
    ATM_PLUS_4 = "ATM+4"
    ATM_PLUS_5 = "ATM+5"
    ATM_MINUS_1 = "ATM-1"
    ATM_MINUS_2 = "ATM-2"
    ATM_MINUS_3 = "ATM-3"
    ATM_MINUS_4 = "ATM-4"
    ATM_MINUS_5 = "ATM-5"
    ITM1 = "ITM1"
    ITM2 = "ITM2"
    ITM3 = "ITM3"
    OTM1 = "OTM1"
    OTM2 = "OTM2"
    OTM3 = "OTM3"


class PredefinedStrategy(str, Enum):
    SHORT_STRADDLE = "Short Straddle"
    LONG_STRADDLE = "Long Straddle"
    SHORT_STRANGLE = "Short Strangle"
    LONG_STRANGLE = "Long Strangle"
    BULL_CALL_SPREAD = "Bull Call Spread"
    BEAR_PUT_SPREAD = "Bear Put Spread"
    BULL_PUT_SPREAD = "Bull Put Spread"
    BEAR_CALL_SPREAD = "Bear Call Spread"
    IRON_CONDOR = "Iron Condor"
    IRON_BUTTERFLY = "Iron Butterfly"
    SHORT_CALL = "Short Call"
    SHORT_PUT = "Short Put"
    LONG_CALL = "Long Call"
    LONG_PUT = "Long Put"
    COVERED_CALL = "Covered Call"
    PROTECTIVE_PUT = "Protective Put"
    CUSTOM = "Custom"


class OnTargetActionOn(str, Enum):
    ON_TARGET_ONLY = "OnTarget_Only"
    ON_TARGET_TRAILING_ONLY = "OnTarget_Trailing_Only"
    ON_TARGET_N_TRAILING_BOTH = "OnTarget_N_Trailing_Both"


class OnSLActionOn(str, Enum):
    ON_SL_ONLY = "OnSL_Only"
    ON_SL_TRAILING_ONLY = "OnSL_Trailing_Only"
    ON_SL_N_TRAILING_BOTH = "OnSL_N_Trailing_Both"


class ReEntryTriggerOn(str, Enum):
    NONE = "None"
    SL_PRICE = "SLPrice"
    ENTRY_PRICE = "EntryPrice"


class DayOfWeek(str, Enum):
    MON = "Mon"
    TUE = "Tue"
    WED = "Wed"
    THU = "Thu"
    FRI = "Fri"