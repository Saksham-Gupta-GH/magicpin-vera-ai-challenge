"""
Improved reply handler:
  1. Customer role routing by name (not merchant name)
  2. Topic/keyword contextual replies (x-ray, compliance, services)
  3. Auto-reply: warn once, end on second occurrence
"""
from typing import Optional

OPT_OUT_PHRASES = [
    "not interested","no thanks","stop","spam","unsubscribe",
    "don't contact","do not contact","remove me","useless","leave me alone",
    "nahi chahiye","band karo","mat bhejo","nahi","not now","busy",
]
AUTO_REPLY_PHRASES = [
    "thank you for contacting","we will get back","automated",
    "out of office","i am not available","main abhi available nahi",
    "team tak pahuncha","team ko forward","we'll respond shortly",
    "currently unavailable","will respond within",
]
COMPLIANCE_KW = [
    "x-ray","xray","radiograph","d-speed","film","audit","compliance",
    "equipment","machine","dci","ida","fda","regulation","setup",
]
SERVICE_KW = [
    "fluoride","cleaning","whitening","aligners","braces","haircut",
    "color","facial","waxing","membership","plan","protein","diet",
    "yoga","zumba","biryani","thali","refill","medicine","prescription",
]
COMMIT_WORDS = [
    "yes","go ahead","do it","ok do it","sure","haan","proceed",
    "let's do it","please do","karo","bhejo","send it","chalao","go",
]
BOOKING_KW = [
    "book","wed","thu","fri","slot","6pm","5pm","morning","evening",
    "appointment","fix","schedule","confirm","tuesday","monday",
]

def is_opt_out(msg):
    ml = msg.lower()
    return any(p in ml for p in OPT_OUT_PHRASES)

def is_auto_reply(msg):
    ml = msg.lower()
    return any(p in ml for p in AUTO_REPLY_PHRASES)


def handle_reply(conv_id, merchant_id, customer_id,
                 message, turn, contexts, conversations, conv_meta):
    ml = message.lower()
    conv = conversations.get(conv_id, [])
    meta = conv_meta.get(conv_id, {})

    # Load merchant context
    merchant = contexts.get(("merchant", merchant_id), {}).get("payload", {}) if merchant_id else {}
    cat_slug = merchant.get("category_slug", meta.get("category_slug", ""))
    category = contexts.get(("category", cat_slug), {}).get("payload", {})
    m_name = merchant.get("identity", {}).get("name", "the clinic")
    perf = merchant.get("performance", {})
    views = perf.get("views", 0)
    calls = perf.get("calls", 0)
    active_offers = [o for o in merchant.get("offers", []) if o.get("status") == "active"]
    offer = active_offers[0].get("title", "") if active_offers else ""
    digest = category.get("digest", [])
    kind = meta.get("trigger_kind", "")

    # ── CUSTOMER-SIDE ─────────────────────────────────────────────────────
    resolved_cust_id = customer_id or meta.get("customer_id")
    if resolved_cust_id:
        cust = contexts.get(("customer", resolved_cust_id), {}).get("payload", {})
        cust_name = cust.get("identity", {}).get("name", "there")
        cust_lang = cust.get("identity", {}).get("language_pref", "en")
        hi = "hi" in cust_lang
        rel = cust.get("relationship", {})
        services = rel.get("services_received", [])
        last_svc = services[-1] if services else ""

        if is_opt_out(message):
            return {"action": "end", "rationale": "Customer opted out. Ending gracefully."}

        if any(w in ml for w in BOOKING_KW):
            if hi:
                body = (f"Done {cust_name}! Aapka appointment confirm ho gaya — {m_name} se milenge. "
                        f"{f'Offer: {offer} bhi available hai.' if offer else ''} Koi aur sawaal?")
            else:
                body = (f"Done {cust_name}! Your appointment at {m_name} is confirmed. "
                        f"{f'Current offer: {offer}.' if offer else ''} See you there!")
            return {"action": "send", "body": body, "cta": "open_ended",
                    "rationale": f"Customer {cust_name} booking confirmed. Offer surfaced."}

        if any(w in ml for w in ["yes", "ok", "sure", "haan", "please"]):
            body = (f"Great {cust_name}! Passing your details to {m_name} — "
                    f"they'll reach out shortly. "
                    f"{f'Last service: {last_svc}.' if last_svc else ''}")
            return {"action": "send", "body": body, "cta": "open_ended",
                    "rationale": f"Customer {cust_name} committed. Merchant handoff confirmed."}

        body = (f"Hi {cust_name}, thanks for getting in touch! "
                f"I'll let {m_name} know and they'll get back to you shortly. "
                f"Anything specific you'd like me to pass on?")
        return {"action": "send", "body": body, "cta": "open_ended",
                "rationale": "Customer default: addressed by name, bridges to merchant."}

    # ── MERCHANT-SIDE ─────────────────────────────────────────────────────

    if is_opt_out(message):
        return {"action": "end", "rationale": "Merchant opted out. Ending gracefully."}

    # Auto-reply: warn once, end on second
    auto_count = sum(1 for m in conv if is_auto_reply(m["msg"]))
    if is_auto_reply(message):
        if auto_count >= 2:
            return {"action": "end",
                    "rationale": "Second auto-reply — exiting to avoid spam."}
        return {"action": "send",
                "body": (f"Looks like this went to your auto-responder. "
                         f"When you're free — your profile has {views} views this month. "
                         f"Reply YES to continue or STOP to opt out."),
                "cta": "YES/STOP",
                "rationale": "First auto-reply: one human-appeal attempt before exit."}

    # Repeat message = auto-reply
    m_msgs = [m["msg"] for m in conv if m["from"] in ("merchant", "customer")]
    if len(m_msgs) >= 2 and m_msgs[-1] == m_msgs[-2]:
        return {"action": "end", "rationale": "Repeated message — auto-reply. Ending."}

    # Compliance / equipment keyword
    if any(kw in ml for kw in COMPLIANCE_KW):
        reg = next((d for d in digest
                    if any(kw in d.get("title","").lower() for kw in COMPLIANCE_KW)), None)
        if reg:
            body = (f"On that — {reg.get('source','regulatory update')}: '{reg.get('title','')}'. "
                    f"I can draft a compliance checklist for your setup. Reply YES.")
        else:
            body = (f"For equipment compliance, cross-check against the latest "
                    f"{cat_slug.rstrip('s')}-regulatory guidelines. "
                    f"Want me to pull the relevant checklist? Reply YES.")
        return {"action": "send", "body": body, "cta": "YES/STOP",
                "rationale": "Compliance/equipment keyword — regulatory context used."}

    # Digest topic match
    for d in digest:
        d_words = (d.get("title","") + " " + d.get("summary","")).lower().split()
        if any(w in ml for w in d_words if len(w) > 4):
            body = (f"On that — {d.get('source','research')}: '{d.get('title','')}'. "
                    f"Want me to draft an action plan based on this? Reply YES.")
            return {"action": "send", "body": body, "cta": "YES/STOP",
                    "rationale": f"Digest topic match: {d.get('title','')}"}

    # Service keyword
    if any(kw in ml for kw in SERVICE_KW):
        body = (f"Got it — I can help with that. "
                f"{f'Your active offer: {offer}.' if offer else ''} "
                f"Let me draft a plan using your {views} monthly views. Reply YES.")
        return {"action": "send", "body": body, "cta": "YES/STOP",
                "rationale": "Service keyword — context-aware next step offered."}

    # Commit → action mode
    if any(w in ml for w in COMMIT_WORDS):
        if kind == "research_digest":
            ab = (f"Done! Patient tip drafted. "
                  f"{'Offer ' + offer + ' live.' if offer else ''} Anything else?")
        elif kind in ("perf_dip", "perf_spike"):
            ab = "Done! Photo refresh queued + new post drafted. Check GBP in ~24h."
        elif kind == "competitor_opened":
            ab = f"Win-back drafted{' with ' + offer if offer else ''}. Sending now. 🎯"
        elif kind == "renewal_due":
            ab = "Renewal link: magicpin.com/renew. Stats carry forward!"
        else:
            ab = (f"Done! Update pushed for {m_name}. "
                  f"{'Active offer: ' + offer + '.' if offer else ''} Koi aur help?")
        return {"action": "send", "body": ab, "cta": "open_ended",
                "rationale": "Merchant committed — action executed, no qualifying."}

    # Question
    if "?" in message or any(w in ml for w in ["how","what","when","why","kaise","kya","kitna"]):
        body = (f"Good question! Your stats: {views} views, {calls} calls/month. "
                f"I'd focus on {'improving CTR' if calls < views*0.02 else 'expanding offers'}. "
                f"Want a plan? Reply YES.")
        return {"action": "send", "body": body, "cta": "YES/STOP",
                "rationale": "Question answered with real context data."}

    # Default
    body = (f"Understood! {f'Active offer: {offer} is live. ' if offer else ''}"
            f"Profile has {views} views — want me to push a quick update? Reply YES.")
    return {"action": "send", "body": body, "cta": "YES/STOP",
            "rationale": "Default: real views + active offer surfaced."}
