"""Exact route-objective gradient with one action graph resident at a time."""


def backward_record(policy, model, record, menu, config, batch_size):
    import torch
    chosen = record['selected_route']['rows']
    comparison = record.get('comparison_route')
    longer = comparison['rows'] if comparison else []

    def target_logp(row):
        options = menu(row['state'])
        targets = [i for i, action in enumerate(options) if action in row['targets']]
        if not targets:
            raise ValueError('Route action outside menu')
        lp = policy.distribution(row['state'], options)
        return torch.logsumexp(lp[targets], 0), lp

    references = []
    model.set_adapter('reference')
    with torch.no_grad():
        for row in chosen:
            references.append(policy.distribution(row['state'], menu(row['state'])).detach())
    model.set_adapter('policy')
    with torch.no_grad():
        chosen_value = sum(float(target_logp(row)[0]) for row in chosen)
        long_value = sum(float(target_logp(row)[0]) for row in longer)
    gap = chosen_value - long_value
    margin = torch.tensor(config['preference_margin'] - gap, dtype=torch.float64)
    coefficient = config['preference_weight'] * float(margin.sigmoid()) if longer else 0.
    preference = config['preference_weight'] * float(torch.nn.functional.softplus(margin)) if longer else 0.
    kl_sum = 0.
    for row, ref in zip(chosen, references):
        selected, lp = target_logp(row)
        kl = (lp.exp() * (lp - ref)).sum()
        loss = (-(config['imitation_weight'] / len(chosen) + coefficient) * selected
                + config['kl_weight'] / len(chosen) * kl) / batch_size
        if not torch.isfinite(loss):
            raise ValueError('Nonfinite route loss')
        loss.backward()
        kl_sum += float(kl.detach())
        del loss, selected, lp, kl
    for row in longer:
        selected, lp = target_logp(row)
        loss = coefficient * selected / batch_size
        if not torch.isfinite(loss):
            raise ValueError('Nonfinite comparison loss')
        loss.backward()
        del loss, selected, lp
    mean_kl = kl_sum / len(chosen)
    objective = (-config['imitation_weight'] * chosen_value / len(chosen)
                 + preference + config['kl_weight'] * mean_kl) / batch_size
    return dict(loss=objective, mean_kl=mean_kl, gap=gap if longer else None)
