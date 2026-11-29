from sklearn.kernel_ridge import KernelRidge


def fit_surplus_estimate_estimator(features, closeout_tally_outcomes):
    if features.ndim != 2 or len(features) != len(closeout_tally_outcomes):
        raise ValueError('misaligned_training_rows')
    surplus_estimate_estimator = KernelRidge(alpha=.6, kernel='rbf', gamma=.09)
    surplus_estimate_estimator.fit(features, closeout_tally_outcomes)
    return surplus_estimate_estimator
