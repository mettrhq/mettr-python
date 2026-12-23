"""
mettr for Python: live analytics for websites and SaaS products. The client
sends the app's own events, crawlers' visits, 404s, exceptions and
subscriptions; mettr.django, mettr.starlette (FastAPI too) and mettr.flask
send what a request shows on their own.
"""

from mettr._client import VERSION, Event, Mettr, Props, ProxyResponse, Visitor
from mettr._ip import forwarded_for, visitor_ip
from mettr._place import visitor_place
from mettr._transport import Transport, UrllibTransport

__all__ = [
    "VERSION",
    "Event",
    "Mettr",
    "Props",
    "ProxyResponse",
    "Transport",
    "UrllibTransport",
    "Visitor",
    "forwarded_for",
    "visitor_ip",
    "visitor_place",
]
