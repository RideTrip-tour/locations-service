import re

MAX_INT32 = 2_147_483_647
NAME_PATTERN = re.compile(r'^[A-Za-zА-Яа-яЁё0-9\s\-.,№()"\'«»&]+$')
