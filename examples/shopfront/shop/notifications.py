"""Customer e-mails."""


def send_receipt(order):
    return {"to": order.user_id, "subject": f"Receipt: {order.total}"}
