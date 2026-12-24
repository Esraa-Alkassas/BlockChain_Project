"""Optional CPU-only scikit-learn smoke test with disposable training labels."""
from .reference import load_dev, join_labels, extract_features


def main():
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    import sklearn
    import math
    batch, labels = load_dev()
    x = [extract_features(c.candidate, c.context).vector() for c in batch.cases]
    y = join_labels(batch, labels)
    pipeline = make_pipeline(StandardScaler(), LogisticRegression(max_iter=500, random_state=42))
    pipeline.fit(x, y)
    scores = pipeline.predict_proba(x)[:, 1]
    if len(scores) != len(x) or not all(math.isfinite(s) and 0 <= s <= 1 for s in scores):
        raise RuntimeError("Unexpected scoring output")
    print(f"PASS | scikit-learn {sklearn.__version__} | CPU | {len(x)} dev rows | {len(x[0])} features")
    print("Fit and score paths only. No saved model. No validation or test metrics.")


if __name__ == "__main__":
    main()
