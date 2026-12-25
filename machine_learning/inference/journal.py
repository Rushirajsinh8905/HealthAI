"""Offline retrieval demonstration over dated synthetic observations. No API calls."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer

CSV = Path(__file__).resolve().parents[2] / "data/health_lifestyle_dataset.csv"
FIELDS = {
    "sleep hours": "Sleep_Hours",
    "steps": "Steps",
    "exercise minutes": "Exercise_Minutes",
    "water intake liters": "Water_Intake_L",
    "mood score": "Mood_Score",
    "stress level": "Stress_Level",
    "health score": "Health_Score",
}


class Journal:
    """Use lexical retrieval and a deterministic answer template for the offline demo."""

    def __init__(self, user_id):
        frame = pd.read_csv(CSV, usecols=["UserID", "Date", *FIELDS.values()])
        selected = frame[frame.UserID == user_id].sort_values("Date", ascending=False)
        if selected.empty:
            raise ValueError("Unknown synthetic profile")
        self.records = [
            (row.Date, label, getattr(row, field))
            for row in selected.itertuples()
            for label, field in FIELDS.items()
        ]
        self.vectorizer = TfidfVectorizer(stop_words="english")
        self.matrix = self.vectorizer.fit_transform(
            [label for _, label, _ in self.records]
        )

    def answer(self, query):
        scores = (self.matrix @ self.vectorizer.transform([query]).T).toarray().ravel()
        if scores.max() <= 0:
            return "No matching journal field. Try sleep, steps, exercise, water, mood, stress or health score."
        hits = [
            self.records[i] for i in np.argsort(-scores, kind="stable") if scores[i] > 0
        ][:3]
        return "Closest journal entries (latest first for ties)\n" + "\n".join(
            f"  {day} | {label} = {value}" for day, label, value in hits
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-id", type=int, default=100)
    parser.add_argument("--question", default="What were my latest sleep hours?")
    parser.add_argument("--interactive", action="store_true")
    args = parser.parse_args()
    journal = Journal(args.user_id)
    print(f"Offline extractive lookup | synthetic profile {args.user_id}")
    print(journal.answer(args.question))
    if args.interactive:
        while True:
            try:
                question = input("Journal question (blank to exit)> ").strip()
            except EOFError:
                break
            if not question:
                break
            print(journal.answer(question))


if __name__ == "__main__":
    main()
