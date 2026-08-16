import os

from broker.jainamxts.baseurl import (
    get_interactive_url,
    get_market_data_url,
    get_unique_key,
    maybe_hostlookup,
)
from broker.jainamxts.session_state import set_from_login_result
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)


def _broker_error_message(response, fallback: str) -> str:
    try:
        detail = response.json()
    except Exception:
        text = (getattr(response, "text", None) or "").strip()
        return text[:300] if text else fallback
    return (
        detail.get("description")
        or detail.get("message")
        or fallback
    )


def authenticate_broker(request_token):
    try:
        # Get the shared httpx client
        client = get_httpx_client()
        # Fetching the necessary credentials from environment variables
        BROKER_API_KEY = os.getenv("BROKER_API_KEY")
        BROKER_API_SECRET = os.getenv("BROKER_API_SECRET")
        source = (os.getenv("JAINAM_SOURCE") or "WebAPI").strip() or "WebAPI"

        unique_key = maybe_hostlookup(client)

        # XTS / SMPA session login is appKey + secretKey + source.
        # uniqueKey is required after HostLookup. Do not send a dummy accessToken
        # (the callback used to pass the literal "jainamxts", which Jainam rejects).
        payload = {
            "appKey": BROKER_API_KEY,
            "secretKey": BROKER_API_SECRET,
            "source": source,
        }
        if unique_key or get_unique_key():
            payload["uniqueKey"] = unique_key or get_unique_key()

        headers = {"Content-Type": "application/json"}

        session_url = f"{get_interactive_url()}/user/session"
        logger.info(
            "Jainam interactive login POST %s uniqueKey=%s",
            session_url,
            bool(payload.get("uniqueKey")),
        )
        response = client.post(session_url, json=payload, headers=headers)

        if response.status_code == 200:
            result = response.json()
            if result.get("type") == "success":
                session_result = result.get("result") or {}
                token = session_result["token"]
                logger.debug("Auth token received successfully")
                set_from_login_result(session_result)
                interactive_user_id = session_result.get("userID") or session_result.get(
                    "userId"
                )

                # Call get_feed_token() after successful authentication
                feed_token, feed_user_id, feed_error = get_feed_token()
                if feed_error:
                    return token, None, None, f"Feed token error: {feed_error}"

                return token, feed_token, interactive_user_id or feed_user_id, None

            error_message = _broker_error_message(
                response, "Authentication failed. Please try again."
            )
            return None, None, None, f"API error: {error_message}"

        error_message = _broker_error_message(
            response, "Authentication failed. Please try again."
        )
        logger.warning(
            "Jainam session login HTTP %s: %s", response.status_code, error_message
        )
        return None, None, None, f"API error: {error_message}"

    except Exception as e:
        return None, None, None, f"Error during authentication: {str(e)}"


def get_feed_token():
    try:
        # Fetch credentials for feed token
        BROKER_API_KEY_MARKET = os.getenv("BROKER_API_KEY_MARKET")
        BROKER_API_SECRET_MARKET = os.getenv("BROKER_API_SECRET_MARKET")

        # Construct payload for feed token request
        feed_payload = {
            "secretKey": BROKER_API_SECRET_MARKET,
            "appKey": BROKER_API_KEY_MARKET,
            "source": (os.getenv("JAINAM_SOURCE") or "WebAPI").strip() or "WebAPI",
        }

        feed_headers = {"Content-Type": "application/json"}

        # Get feed token
        feed_url = f"{get_market_data_url()}/auth/login"
        client = get_httpx_client()
        feed_response = client.post(feed_url, json=feed_payload, headers=feed_headers)

        feed_token = None
        user_id = None
        if feed_response.status_code == 200:
            feed_result = feed_response.json()
            if feed_result.get("type") == "success":
                feed_token = feed_result["result"].get("token")
                user_id = feed_result["result"].get("userID")
                logger.debug("Feed token received successfully")
            else:
                error_message = _broker_error_message(
                    feed_response, "Feed token request failed. Please check the response."
                )
                return None, None, error_message
        else:
            feed_error_message = _broker_error_message(
                feed_response, "Feed token request failed. Please try again."
            )
            return None, None, f"API Error (Feed): {feed_error_message}"

        return feed_token, user_id, None
    except Exception as e:
        return None, None, f"An exception occurred: {str(e)}"
