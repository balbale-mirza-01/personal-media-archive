import ipaddress

from rest_framework.permissions import BasePermission


def _is_loopback(text):
    try:
        address = ipaddress.ip_address(text.strip())
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return (mapped or address).is_loopback


class IsLocalRequest(BasePermission):
    """For endpoints that look at this computer's disks.

    The dev server's proxy connects from this computer, so the address it
    forwards (X-Forwarded-For) is checked as well.
    """

    message = "This is only possible on the computer that runs the app."

    def has_permission(self, request, view):
        addresses = [request.META.get("REMOTE_ADDR", "")]
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            addresses += forwarded.split(",")
        return all(_is_loopback(a) for a in addresses)
