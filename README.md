1) Requirements intallation in Python 3.9+ environment:

    pip install fastapi uvicorn python-multipart sqlglot openai dotenv pytest

2) Run the server

    Set the value of OPENAI_APIKEY variable to your API key. After that run the below command.

    uvicorn main:app --reload

3) Run test cases

    pytest -sv


