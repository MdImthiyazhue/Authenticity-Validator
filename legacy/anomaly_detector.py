from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.ensemble import IsolationForest

class TextAnomalyDetector:
    def __init__(self):
        self.vectorizer = None
        self.model = None

    def train(self, corpus):
        self.vectorizer = TfidfVectorizer(stop_words="english")
        X = self.vectorizer.fit_transform(corpus)
        self.model = IsolationForest(contamination=0.1, random_state=42)
        self.model.fit(X)

    def is_trained(self):
        return self.model is not None and self.vectorizer is not None

    def normalize_score(self, raw_score, min_val=-0.5, max_val=0.5):
        score = (raw_score - min_val) / (max_val - min_val)
        return max(0.0, min(1.0, score))  # Clamp between 0 and 1

    def score(self, text):
        if not self.is_trained():
            return 0.0, "model_not_trained"
        if not text or len(text.strip()) < 10:
            return 0.0, "invalid_input"
        X = self.vectorizer.transform([text])
        raw_score = self.model.decision_function(X)[0]
        label = "normal" if raw_score >= -0.1 else "anomaly"
        normalized = self.normalize_score(raw_score)
        return normalized, label