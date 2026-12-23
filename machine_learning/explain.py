"""Exact Shapley values for the raw output of a fitted tree ensemble, per original feature.

Each explained event x is compared with every background event b. A coalition S takes the
features in S from x and the others from b. For one leaf, let A be the features on which only
x satisfies the path and B those on which only b does. The leaf is reached exactly by the
coalitions with A inside S and B outside S, which gives the closed form used below. Imputed,
scaled, indicator and one-hot columns belong to the original feature they come from.
"""

import re
from math import factorial

import numpy as np

CHUNK = 256


def column_owners(preprocess):
    """Original feature index of every column the preprocessor produces."""
    return [int(re.search(r"x(\d+)", name)[1]) for name in preprocess.get_feature_names_out()]


def weights(size):
    """Shapley weights of one leaf for a feature in A and in B, by (|A|, |B|)."""
    first, second = np.zeros((size + 1, size + 1)), np.zeros((size + 1, size + 1))
    for a in range(size + 1):
        for b in range(size + 1 - a):
            if a:
                first[a, b] = factorial(a - 1) * factorial(b) / factorial(a + b)
            if b:
                second[a, b] = -factorial(a) * factorial(b - 1) / factorial(a + b)
    return first, second


class ForestExplainer:
    def __init__(self, preprocess, forest, features):
        self.preprocess, self.forest, self.features = preprocess, forest, features
        self.owners = column_owners(preprocess)
        self.full = np.uint16(2**features - 1)
        self.popcount = np.array([i.bit_count() for i in range(2**features)], dtype=np.uint8)
        self.first, self.second = weights(features)
        values = []
        for estimator in forest.estimators_:
            tree = estimator.tree_
            share = tree.value[:, 0, :]
            share = share[:, 1] / share.sum(axis=1)
            values.append(share[tree.children_left == -1])
        self.values = np.concatenate(values) / len(forest.estimators_)

    def masks(self, matrix):
        """For each event and leaf, a bit per feature: does it satisfy the whole path?"""
        # The fitted trees compare float32 inputs, so use the same conversion.
        columns = self.preprocess.transform(matrix).astype(np.float32)
        leaves = []
        for estimator in self.forest.estimators_:
            tree = estimator.tree_
            nodes = np.empty((tree.node_count, len(matrix)), dtype=np.uint16)
            nodes[0] = self.full
            for node in np.flatnonzero(tree.children_left != -1):
                left = columns[:, tree.feature[node]] <= tree.threshold[node]
                without = nodes[node] & ~np.uint16(1 << self.owners[tree.feature[node]])
                nodes[tree.children_left[node]] = np.where(left, nodes[node], without)
                nodes[tree.children_right[node]] = np.where(left, without, nodes[node])
            leaves.append(nodes[tree.children_left == -1])
        return np.concatenate(leaves).T

    def explain(self, matrix, background):
        """Contributions (events x features) and the mean background output."""
        events, others = self.masks(matrix), self.masks(background)
        base = float(((others == self.full) @ self.values).mean())
        # Background events with the same mask at a leaf act alike, so count them once.
        size, grouped = 2**self.features, []
        for start in range(0, others.shape[1], CHUNK):
            part = others[:, start : start + CHUNK]
            keys = part + np.arange(part.shape[1]) * size
            counts = np.bincount(keys.ravel(), minlength=part.shape[1] * size)
            found = np.flatnonzero(counts)
            grouped.append((start + found // size, found % size, counts[found]))
        leaf, theirs, counts = (np.concatenate(items) for items in zip(*grouped))
        theirs = theirs.astype(np.uint16)
        weight = self.values[leaf] * counts / len(others)
        coalition = np.arange(size)
        members = [(coalition >> feature) & 1 == 1 for feature in range(self.features)]
        result = np.zeros((len(matrix), self.features))
        for row, own in enumerate(events):
            mine = own[leaf]
            reachable = (mine | theirs) == self.full
            mine, other, share = mine[reachable], theirs[reachable], weight[reachable]
            a, b = mine & ~other, other & ~mine
            sizes = self.popcount[a], self.popcount[b]
            for mask, table in ((a, self.first), (b, self.second)):
                total = np.bincount(mask, weights=share * table[sizes], minlength=size)
                result[row] += [total[member].sum() for member in members]
        return result, base


def by_feature(values, owners, features):
    return np.bincount(owners, weights=values, minlength=features)
