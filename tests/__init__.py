"""Тесты ядра MedReport.

Запуск из корня проекта::

    python -m unittest discover -s tests -t .
"""

import logging

# В тестах не нужен вывод предупреждений ядра в консоль.
logging.getLogger("medreport").addHandler(logging.NullHandler())
logging.getLogger("medreport").propagate = False
