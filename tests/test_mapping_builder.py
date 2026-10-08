"""Column matching for uploaded files (app/mapping_builder.py): the guesses the Data & Run page starts from."""
import mapping_builder as mb

UCI = ["InvoiceNo", "StockCode", "Description", "Quantity", "InvoiceDate", "UnitPrice", "CustomerID", "Country"]
SUPERSTORE = ["Row ID", "Order ID", "Order Date", "Ship Date", "Ship Mode", "Customer ID", "Customer Name",
              "Segment", "Country", "City", "State", "Postal Code", "Region", "Product ID", "Category",
              "Sub-Category", "Product Name", "Sales", "Quantity", "Discount", "Profit"]


def test_uci_columns():
    g = mb.suggest(UCI)
    assert g["transaction_id"] == "InvoiceNo"
    assert g["transaction_date"] == "InvoiceDate"
    assert g["customer_id"] == "CustomerID"
    assert g["product_id"] == "StockCode"
    assert g["quantity"] == "Quantity"
    assert g["unit_price"] == "UnitPrice"
    assert g["product_name"] == "Description"


def test_superstore_columns_and_cost_from_profit():
    g = mb.suggest(SUPERSTORE)
    assert g["transaction_id"] == "Order ID"
    assert g["transaction_date"] == "Order Date"
    assert g["customer_id"] == "Customer ID"
    assert g["product_id"] == "Product ID"
    assert g["net_sales"] == "Sales"
    assert g["discount_amount"] == "Discount"
    assert g["sub_category"] == "Sub-Category"
    assert g["unit_cost"] == mb.PROFIT_CALC and g[mb.PROFIT_COLUMN] == "Profit"


def test_a_column_is_never_used_twice():
    for cols in (UCI, SUPERSTORE):
        used = [v for k, v in mb.suggest(cols).items() if v != mb.PROFIT_CALC]
        assert len(used) == len(set(used))


def test_names_are_normalised():
    assert mb.norm("Customer_ID ") == "customer id"
    assert mb.norm("Sub-Category") == "sub category"
