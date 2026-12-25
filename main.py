"""
main.py: a command line risk report for the default watchlist.

    python main.py                  print the table
    python main.py --csv FILE       also write it to FILE
    python main.py --email          email the coins that moved sharply today
"""

import argparse
import csv
import smtplib
import sys
from email.message import EmailMessage

import requests

import analytics
import database
from config import EMAIL, RISK

COLUMNS = ("symbol", "volatility_pct", "max_drawdown_pct", "return_pct", "var_pct",
           "sharpe", "beta", "tier")


def risk_table() -> tuple:
    book = analytics.Book(0)  # no account: the default watchlist
    rows = [s for s in (book.coin_stats(cid) for cid in book.coins) if s]
    return book, sorted(rows, key=lambda r: -r["volatility_pct"])


def send_email(lines: list):
    subject, text = "QuantRisk alert", "\n".join(lines)
    if not (EMAIL["enabled"] and EMAIL["sender"] and EMAIL["recipient"]):
        sys.exit("Set EMAIL_ENABLED, EMAIL_SENDER and EMAIL_RECIPIENT to send email.")
    if EMAIL["provider"] == "resend":
        response = requests.post(
            "https://api.resend.com/emails", timeout=10,
            headers={"Authorization": f"Bearer {EMAIL['resend_api_key']}"},
            json={"from": EMAIL["sender"], "to": [EMAIL["recipient"]],
                  "subject": subject, "text": text})
        response.raise_for_status()
        return
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = (
        EMAIL["sender"], EMAIL["recipient"], subject)
    message.set_content(text)
    with smtplib.SMTP(EMAIL["smtp_host"], EMAIL["smtp_port"], timeout=15) as server:
        server.starttls()
        server.login(EMAIL["sender"], EMAIL["password"])
        server.send_message(message)


def main():
    parser = argparse.ArgumentParser(description="QuantRisk risk report")
    parser.add_argument("--csv", metavar="FILE", help="write the table to FILE")
    parser.add_argument("--email", action="store_true", help="email today's sharp moves")
    args = parser.parse_args()

    database.init_db()
    book, rows = risk_table()
    print(book.source()["label"])
    print("".join(f"{c.replace('_pct', ' %'):>18}" for c in COLUMNS))
    for row in rows:
        print("".join(f"{str(row[c]):>18}" for c in COLUMNS))

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=COLUMNS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

    if args.email:
        limit = RISK["alert_threshold_pct"]
        moves = [f"{q['symbol']}: {q['change_24h']:+.2f}% in 24 hours, ${q['price']:,.4f}"
                 for q in book.quotes.values()
                 if q["source"] == "live" and abs(q["change_24h"]) >= limit]
        if not moves:
            print(f"No coin moved {limit:g}% or more on live prices. Nothing sent.")
        else:
            send_email(moves)
            print(f"Sent {len(moves)} line(s).")


if __name__ == "__main__":
    main()
