"""Optional reproducible offline training. Run with scikit-learn 1.8.0.

Each tree is a class name or [feature, threshold, left child, right child].
An unweighted majority vote is used at inference time. No STEP files required.
"""
import json
from pathlib import Path
from random import Random

import cadquery as cq
from sklearn.ensemble import RandomForestClassifier

from classify import descriptors


def examples(count=60):
    rng = Random(921)
    u = rng.uniform
    for i in range(count):
        w = u(20, 90)
        for label, thickness in [("plate", u(0.025, 0.32)), ("block", u(0.36, 1))]:
            x, z = w * (u(1, 3) if i % 5 else 1), w * thickness
            p = cq.Workplane("XY").box(x, w, z)
            if i % 3 == 1:
                p = p.edges("|Z").fillet(u(0.03, 0.21) * w)
            if i % 4:
                if i % 5:
                    p = p.faces(">Z").workplane().rect(x / 2, w / 2).vertices().hole(w * u(.06, .4))
                else:
                    p = p.faces(">Z").workplane().hole(w * u(.2, .86))
            yield label, p.val()
        for label, ratio in [("flange", u(.04, .85)), ("shaft", u(1, 7))]:
            z = ratio * w
            p = cq.Workplane("XY").circle(w / 2).extrude(z * .6)
            p = p.faces(">Z").workplane().circle(w * (u(.23, .48) if i % 4 else .5)).extrude(.4 * z)
            if i % 3:
                p = p.faces(">Z").workplane().hole(u(.08, .4 if i % 4 else .92) * w)
            if i % 2 and label == "flange":
                p = p.faces("<Z").workplane().polarArray(w * .39, 0, 360, 4).hole(.09 * w)
            yield label, p.val()

        # Non-prismatic, oblique or irregular examples for the fallback class.
        if i % 4 == 0:
            shape = cq.Solid.makeCone(w, w / 2, u(.2, 5) * w)
        elif i % 4 == 1:
            shape = cq.Solid.makeSphere(w, angleDegrees1=-90)
        elif i % 4 == 2:
            shape = cq.Solid.makeCylinder(w, w * u(.3, 5)).rotate((0,0,0), (1,0,0), u(10, 80))
        else:
            shape = cq.Solid.makeBox(w, w * u(.2, 1), w).rotate((0,0,0), (1,1,0), u(10, 80))
        yield "other", shape


def train(destination=None):
    labels, rows = zip(*((label, descriptors(shape)[0]) for label, shape in examples()))
    keys = list(rows[0])
    model = RandomForestClassifier(n_estimators=13, max_depth=5, max_features=3,
                                   random_state=36)
    model.fit([list(row.values()) for row in rows], labels)

    def branch(tree, i=0):
        if tree.children_left[i] < 0:
            return str(model.classes_[tree.value[i, 0].argmax()])
        return [keys[tree.feature[i]], round(float(tree.threshold[i]), 8),
                branch(tree, tree.children_left[i]), branch(tree, tree.children_right[i])]

    trees = [json.dumps(branch(m.tree_)) for m in model.estimators_]
    path = Path(destination) if destination else Path(__file__).with_name("model.json")
    path.write_text("[\n" + ",\n".join(trees) + "\n]\n", encoding="utf-8")
    return len(labels)


if __name__ == "__main__":
    train()
