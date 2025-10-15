import google.generativeai as genai
import os
from dotenv import load_dotenv

load_dotenv()


# Configure Gemini with your API key
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))

# Choose the model
model = genai.GenerativeModel("gemini-2.0-flash")

# Generate a response
response = model.generate_content("Hello Gemini! How are you today?")

# Print the response
print(response.text)
