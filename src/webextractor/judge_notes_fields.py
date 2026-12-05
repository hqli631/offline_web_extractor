"""Bind typed candidate evaluation to independently selected note-aware source scope."""
from copy import deepcopy
from . import judge_source_notes as source
from . import judge_field_evidence as base
from .judge_pilot import digest
from .judge_concise_locked import project as project_concise
from .judge_scope_inventory import project as project_inventory
from .judge_source_scope import project as project_source

VERSION='judge-notes-fields-4.0.0-experimental'


def lock_prompt(prompt,receipt):
    value=base.lock_prompt(prompt,source.checked_receipt(prompt,receipt))
    value['protocol']['version']=VERSION
    value['note_source_receipt_sha256']=digest(receipt)
    return value


def validate_locked(content,prompt,receipt):
    projected=deepcopy(prompt)
    if projected['protocol']['version']!=VERSION:raise ValueError('Notes field protocol drift')
    projected['protocol']['version']=base.VERSION;projected.pop('note_source_receipt_sha256')
    original=project_source(project_concise(project_inventory(base.project(projected))))
    if prompt!=lock_prompt(original,receipt):raise ValueError('Notes field binding drift')
    checked=base.validate_locked(content,projected,source.checked_receipt(original,receipt))
    checked.update(version=VERSION,note_source_receipt_sha256=digest(receipt))
    return checked
