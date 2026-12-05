"""Bind compiled source ledger to unchanged discriminated candidate ratings."""
from . import judge_membership_compiler as source
from . import judge_rating_variants as base
from .judge_pilot import digest
VERSION='judge-compiled-ratings-4.10.0-experimental'

def checked_source(original,receipt):
    if source.validate_source(receipt['original_response'],source.prepare_source(original),original)!=receipt:raise ValueError('Compiled receipt drift')
    return receipt['ledger_receipt']

def lock_prompt(original,receipt):
    value=base.lock_prompt(original,checked_source(original,receipt))
    value['source_receipt_sha256']=digest(receipt);value['protocol']['version']=VERSION
    return value

def validate_locked(content,prompt,receipt,original):
    if prompt!=lock_prompt(original,receipt):raise ValueError('Compiled candidate prompt drift')
    prior=checked_source(original,receipt)
    result=base.validate_locked(content,base.lock_prompt(original,prior),prior,original)
    result.update(version=VERSION,source_receipt_sha256=digest(receipt),compiled_membership_bound=True)
    return result
