"""AWS Lambda entry point: API Gateway HTTP API (payload v2) events into Django's WSGI app."""

from apig_wsgi import make_lambda_handler
from tzfpy import get_tz

from config.wsgi import application

# tzfpy loads its boundary data on the first lookup (~0.5 s). Doing it here moves that cost
# into Lambda's init phase, which runs at full CPU, instead of the first plan request.
get_tz(-104.99, 39.74)

handler = make_lambda_handler(application)
