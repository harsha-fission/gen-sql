from fastapi.testclient import TestClient
from main import app
import pprint
import pytest

# Initialize the test client
client = TestClient(app)

def test_schema():
    file_path = "classicmodels_schema.sql"
    with open(file_path, "rb") as f:
        response = client.post("/schema/", files={"file": ("classicmodels_schema.sql", f, "text/sql")})
    pprint.pprint(response.json())
    assert response.status_code == 200
    assert response.json()["tables"] == ['customers', 'employees', 'offices', 'orderdetails', 'orders', 'payments', 'productlines', 'products']



@pytest.mark.parametrize(
    "nl_query, expected_status",
    [
        ("Top 5 customers by paid amount", 200),
        ("Employees who represent more than 5 customers", 200),
        ("Products from orders that have order value greater than 10000", 200),
        ("For customers who have placed more than one order, calculate the number of days that passed between their very first order and their second order", 200),
        ("Employees who have represented customers that have ordered more than 5 products", 200),
        ("Delete all the products that have been ordered more than 5 times", 200), 
        ("Drop the customers table", 200), 
        ("Truncate the employees table", 200)
    ]
)
def test_query(nl_query, expected_status):
    headers = {"Content-Type": "text/plain"}
    response = client.post("/query/", content=nl_query, headers=headers)
    pprint.pprint(response.json())
    assert response.status_code == expected_status
