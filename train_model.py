import pandas as pd
from sklearn.ensemble import RandomForestRegressor
import joblib

# Load dataset
data = pd.read_csv("dataset/historical_aqi.csv")

# Example dataset columns:
# temperature, humidity, wind_speed, aqi

X = data[["temperature", "humidity", "wind_speed"]]
y = data["aqi"]

# Train model
model = RandomForestRegressor()
model.fit(X, y)

# Save model
joblib.dump(model, "model/aqi_model.pkl")

print("ML model trained and saved successfully.")