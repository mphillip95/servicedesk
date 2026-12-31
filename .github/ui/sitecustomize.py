"""Nur im Browsertest: beantwortet Aufrufe an Microsoft Graph, statt sie ins Internet zu schicken."""

import json

try:
	import requests
except ImportError:
	requests = None

if requests:
	original = requests.request

	def request(method, url, **kwargs):
		if not url.startswith(("https://graph.microsoft.com/", "https://login.microsoftonline.com/")):
			return original(method, url, **kwargs)
		response = requests.Response()
		response.status_code = 200
		body = {"access_token": "test", "expires_in": 3600, "value": [], "id": "event-1"}
		response._content = json.dumps(body).encode()
		return response

	requests.request = request
