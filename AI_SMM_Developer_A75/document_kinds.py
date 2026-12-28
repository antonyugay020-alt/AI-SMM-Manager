"""Document sections of a project, in one place (1.4).

``library`` («Справочные материалы») holds what the owner brings but no SMM
document is: contracts, price lists, company details, certificates.  It takes
part in no chain of linked documents and no content-plan reading, so a price
list can no longer be taken for a plan.
"""
from __future__ import annotations

KINDS = ('strategy', 'plans', 'calendar', 'tasks', 'analytics', 'library')
TITLES = {'strategy': 'Стратегии', 'plans': 'Планы и схемы', 'calendar': 'Контент-планы',
          'tasks': 'Задачи', 'analytics': 'Аналитика', 'library': 'Справочные материалы'}
# Where a document's file copy is written in the project folder.
FOLDERS = {'strategy': 'strategies', 'calendar': 'content_plans', 'plans': 'diagrams',
           'analytics': 'reports', 'tasks': 'texts', 'library': 'texts'}


def folder(kind) -> str:
    return FOLDERS.get(kind, 'texts')
