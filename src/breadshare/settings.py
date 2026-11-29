from datetime import datetime

TITLE = '面包柜闭店余量转赠'
MODEL_LABEL = '核岭回归'
TARGET_NAME = '闭店可转赠件数'
CLASSIFIER = False
TARGET_MAX = 91
HIGH_FIRST = True
QUANTILE = None
EXPOSURE_LIMIT = 54.6
SIGNALS = (('on_hand', '闭店前货量/件', 2.0, 94.0), ('passers', '晚间客流/人', 8.0, 250.0), ('weather', '降雨/mm', 0.0, 42.0))
COHORTS = ('步行街柜', '交通枢纽柜', '社区柜')
CROSS_FIELDS = (0, 1)
MIN_GROUP = 6
CHANNELS = ('配送手提箱', '夜间交接位', '收据联')
CHANNEL_LIMITS = (10, 9, 10)
CAPACITY_LABEL = '配送手提箱'
AREA_LIMIT = 2
MAX_AREA_SHARES = {}
DEFAULT_BUDGET = 17
HISTORIC_SNAPSHOT_HOURS = 4
EMBARGO_HOURS = 48
VALIDATION_START = datetime.fromisoformat('2026-09-16T00:00:00+00:00')
EVALUATION_END = datetime.fromisoformat('2026-10-10T00:00:00+00:00')
FREEZE = datetime.fromisoformat('2026-10-15T12:00:00+00:00')
