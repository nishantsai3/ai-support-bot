from openai import OpenAI
import os

client = OpenAI(api_key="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")

#response = client.chat.completions.create(
#    model="gpt-4o-mini",
#    messages=[{"role": "user", "content": "Hello"}]
#)

response = client.chat.completions.create(
    model="gpt-5-mini",
    messages=[
        {"role": "system", "content": "You are a helpful assistant."},
        {"role": "user", "content": "Hello! How are you?"}
    ]
)

print(response.choices[0].message.content)



