import importlib.util
import unittest


@unittest.skipUnless(importlib.util.find_spec('torch'), 'torch required')
class StreamingGradientTests(unittest.TestCase):
    def compare(self, paired):
        import torch
        from tools.realweb20_streaming import backward_record

        class Model(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.weight = torch.nn.Parameter(torch.tensor([[.2, -.1], [.5, .4]], dtype=torch.float64))
                self.active = 'policy'

            def set_adapter(self, active):
                self.active = active

        class Policy:
            def __init__(self, model):
                self.model = model

            def distribution(self, state, options):
                logits = self.model.weight[state['index']]
                if self.model.active == 'reference':
                    logits = logits.detach() + torch.tensor([.05, -.03], dtype=torch.float64)
                return logits.log_softmax(0)

        chosen = [{'state': {'index': i}, 'targets': [target]} for i, target in [(0, 0), (1, 1)]]
        longer = [{'state': {'index': i}, 'targets': [target]} for i, target in [(0, 1), (1, 0), (0, 0)]]
        config = dict(imitation_weight=1., preference_weight=.25, preference_margin=.2, kl_weight=.1)
        record = dict(selected_route=dict(rows=chosen), comparison_route=dict(rows=longer) if paired else None)
        model = Model()
        policy = Policy(model)
        selected = [policy.distribution(row['state'], [0, 1])[row['targets'][0]] for row in chosen]
        kl = []
        for row in chosen:
            lp = policy.distribution(row['state'], [0, 1])
            model.set_adapter('reference')
            ref = policy.distribution(row['state'], [0, 1]).detach()
            model.set_adapter('policy')
            kl.append((lp.exp() * (lp-ref)).sum())
        objective = -torch.stack(selected).mean() + .1 * torch.stack(kl).mean()
        if paired:
            long_sum = sum(policy.distribution(row['state'], [0, 1])[row['targets'][0]] for row in longer)
            objective = objective + .25 * torch.nn.functional.softplus(.2 - (sum(selected)-long_sum))
        objective = objective / 2
        objective.backward()
        expected_grad = model.weight.grad.clone()
        expected_value = float(objective.detach())
        model.zero_grad(set_to_none=True)
        result = backward_record(policy, model, record, lambda state: [0, 1], config, 2)
        torch.testing.assert_close(model.weight.grad, expected_grad, rtol=1e-10, atol=1e-10)
        self.assertAlmostEqual(result['loss'], expected_value, places=10)

    def test_paired_route_exact_gradient(self):
        self.compare(True)

    def test_unpaired_route_exact_gradient(self):
        self.compare(False)
