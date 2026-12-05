"""Inference routing boundary for a future repair-only adapter experiment.

Not wired into completed experiments. Routing never reads hidden quality.
"""
def branch_for(state,options):
    feedback=state.get('feedback')
    eligible=(state.get('rule') is not None and state.get('execution') is not None
        and feedback is not None and feedback.get('passed') is False
        and state.get('validation') is None and len(options)>1)
    names={a['action'] for a in options}
    if eligible and 'stop_and_publish' in names and names&{'revise_rule','add_exclusion','remove_exclusion'}:
        return 'repair'
    return 'original'
