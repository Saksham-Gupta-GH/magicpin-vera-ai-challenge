import time
from datetime import datetime
from typing import Any, Optional
from fastapi import FastAPI
from pydantic import BaseModel
from reply_handler import handle_reply

app = FastAPI()
START = time.time()

# (scope, context_id) -> {version, payload}
contexts: dict = {}
# conversation_id -> list of {from, msg}
conversations: dict = {}
# conversation_id -> {merchant_id, trigger_id, category_slug}
conv_meta: dict = {}

# ---------------------------------------------------------------------------
# OPT-OUT / AUTO-REPLY DETECTION
# ---------------------------------------------------------------------------

OPT_OUT_PHRASES = [
    "not interested", "no thanks", "stop", "spam", "unsubscribe",
    "don't contact", "do not contact", "remove me", "useless",
    "bother", "leave me alone", "nahi chahiye", "band karo",
    "mat bhejo", "not now", "busy", "baad mein",
]

AUTO_REPLY_PHRASES = [
    "thank you for contacting", "we will get back", "automated",
    "out of office", "i am not available", "main abhi available nahi",
    "team tak pahuncha", "team ko forward", "we'll respond shortly",
    "currently unavailable", "will respond within",
]

def is_opt_out(msg: str) -> bool:
    ml = msg.lower()
    return any(p in ml for p in OPT_OUT_PHRASES)

def is_auto_reply(msg: str) -> bool:
    ml = msg.lower()
    return any(p in ml for p in AUTO_REPLY_PHRASES)

# ---------------------------------------------------------------------------
# COMPOSE — context-aware message builder
# ---------------------------------------------------------------------------

def compose(category: dict, merchant: dict, trigger: dict,
            customer: Optional[dict] = None) -> dict:
    slug = category.get("slug", "general")
    m_name = merchant.get("identity", {}).get("name", "there")
    owner = merchant.get("identity", {}).get("owner_first_name", "there")
    langs = merchant.get("identity", {}).get("languages", ["en"])
    locality = merchant.get("identity", {}).get("locality", "your area")
    hi_en = "hi" in langs

    perf = merchant.get("performance", {})
    views = perf.get("views", 0)
    calls = perf.get("calls", 0)
    ctr = perf.get("ctr", 0.0)
    delta_views = perf.get("delta_7d", {}).get("views_pct", 0)
    delta_calls = perf.get("delta_7d", {}).get("calls_pct", 0)

    signals = merchant.get("signals", [])
    sub = merchant.get("subscription", {})
    days_left = sub.get("days_remaining", 0)
    sub_status = sub.get("status", "active")

    active_offers = [o for o in merchant.get("offers", []) if o.get("status") == "active"]
    offer_title = active_offers[0].get("title", "") if active_offers else ""

    cust_agg = merchant.get("customer_aggregate", {})
    lapsed = cust_agg.get("lapsed_180d_plus", 0)
    total_cust = cust_agg.get("total_unique_ytd", 0)

    peer = category.get("peer_stats", {})
    peer_ctr = peer.get("avg_ctr", 0.030)
    peer_reviews = peer.get("avg_reviews", 50)

    digest = category.get("digest", [])
    digest_item = digest[0] if digest else {}

    kind = trigger.get("kind", "")
    scope = trigger.get("scope", "merchant")
    payload = trigger.get("payload", {})
    sup_key = trigger.get("suppression_key", f"sup_{int(time.time())}")

    # Category-aware prefix/voice
    if slug == "dentists":
        prefix = f"Dr. {owner}"
        peer_label = "dental practices"
    elif slug == "gyms":
        prefix = owner
        peer_label = "gyms"
    elif slug == "salons":
        prefix = owner
        peer_label = "salons"
    elif slug == "restaurants":
        prefix = owner
        peer_label = "restaurants"
    elif slug == "pharmacies":
        prefix = owner
        peer_label = "pharmacies"
    else:
        prefix = owner
        peer_label = "businesses"

    send_as = "vera"
    cta = "YES/STOP"
    body = ""
    rationale = ""

    # ------------------------------------------------------------------
    # CUSTOMER-FACING TRIGGERS
    # ------------------------------------------------------------------
    if scope == "customer" and customer:
        send_as = "merchant_on_behalf"
        cust_name = customer.get("identity", {}).get("name", "there")
        cust_lang = customer.get("identity", {}).get("language_pref", "en")
        state = customer.get("state", "active")
        rel = customer.get("relationship", {})
        visits = rel.get("visits_total", 1)
        last_visit = rel.get("last_visit", "")
        services = rel.get("services_received", [])
        last_service = services[-1] if services else ""
        hi_cust = "hi" in cust_lang

        if kind == "recall_due":
            if hi_cust:
                body = (f"Hi {cust_name}, {m_name} se message hai. "
                        f"Aapke regular checkup ka time ho gaya hai — "
                        f"aap {visits} baar aa chuke hain. "
                        f"{f'Last time {last_service} hua tha. ' if last_service else ''}"
                        f"Kya is hafte appointment book karein? Reply YES.")
            else:
                body = (f"Hi {cust_name}, this is {m_name}. "
                        f"Your regular checkup is due — you've visited us {visits} times. "
                        f"{f'Your last service was {last_service}. ' if last_service else ''}"
                        f"Shall I book a slot for you this week? Reply YES.")
            rationale = (f"Customer recall: {visits} visits, last service '{last_service}', "
                         f"state={state}. Binary YES CTA, personalised to visit history.")

        elif kind == "appointment_tomorrow":
            if hi_cust:
                body = (f"Hi {cust_name}! Kal ka appointment confirm karna chahte the — "
                        f"{m_name}. Koi change? Reply YES to confirm ya call karein.")
            else:
                body = (f"Hi {cust_name}, quick reminder from {m_name} — "
                        f"you have an appointment tomorrow. Reply YES to confirm.")
            cta = "YES/STOP"
            rationale = "Day-before reminder with single confirm CTA."

        elif kind in ("customer_lapsed_soft", "winback"):
            if offer_title:
                offer_hook = f"We have a special offer just for you: {offer_title}. "
            else:
                offer_hook = ""
            body = (f"Hi {cust_name}, it's been a while since your last visit to {m_name}! "
                    f"{offer_hook}We'd love to see you again. "
                    f"Reply YES and I'll find you the next available slot.")
            rationale = "Win-back with real offer anchor, loss-aversion framing."

        elif kind in ("trial_followup",):
            body = (f"Hi {cust_name}, how was your first experience at {m_name}? "
                    f"If you'd like to continue, reply YES and I'll set up your next visit.")
            rationale = "Trial follow-up asking for feedback + next booking."

        elif kind == "chronic_refill_due":
            body = (f"Hi {cust_name}, {m_name} here — your regular refill is likely due. "
                    f"Want us to have it ready for pickup? Reply YES.")
            rationale = "Pharmacy refill reminder, effort-externalised."

        else:
            body = (f"Hi {cust_name}, {m_name} here. "
                    f"We have a special update for you. Reply YES to know more.")
            rationale = f"Generic customer trigger: {kind}."

        return {"body": body, "cta": cta, "send_as": send_as,
                "suppression_key": sup_key, "rationale": rationale}

    # ------------------------------------------------------------------
    # MERCHANT-FACING TRIGGERS
    # ------------------------------------------------------------------
    ctr_pct = round(ctr * 100, 1)
    peer_ctr_pct = round(peer_ctr * 100, 1)
    delta_v_pct = round(abs(delta_views) * 100, 1)
    delta_c_pct = round(abs(delta_calls) * 100, 1)

    if kind == "research_digest":
        title = digest_item.get("title", "a new finding relevant to your practice")
        source = digest_item.get("source", "an industry journal")
        trial_n = digest_item.get("trial_n", "")
        n_str = f" ({trial_n}-patient study)" if trial_n else ""
        if hi_en:
            body = (f"{prefix}, abhi {source} ka naya update aaya hai{n_str}: "
                    f"'{title}'. "
                    f"Apne {total_cust} patients ke liye ek WhatsApp tip ready kar sakta hoon. "
                    f"2 minute ka kaam. Reply YES?")
        else:
            body = (f"{prefix}, {source} just published{n_str}: '{title}'. "
                    f"I can draft a patient-friendly WhatsApp tip based on this for your "
                    f"{total_cust} customers — takes 2 mins. Reply YES?")
        cta = "YES/STOP"
        rationale = (f"Research digest: '{title}' from {source}. "
                     f"Anchored on study + {total_cust} customer count. Effort-externalised.")

    elif kind == "perf_dip":
        direction = "dropped" if delta_views < 0 else "slowed"
        if hi_en:
            body = (f"{prefix}, ek zaroori update: aapke profile views {direction} "
                    f"{delta_v_pct}% is week — ab sirf {views} views hain 30 din mein. "
                    f"Aapka CTR {ctr_pct}% hai, {peer_label} median {peer_ctr_pct}% se "
                    f"{'neeche' if ctr < peer_ctr else 'upar'}. "
                    f"Profile photos refresh karu? Reply YES.")
        else:
            body = (f"{prefix}, your profile views {direction} {delta_v_pct}% this week "
                    f"to {views} views/30d. Your CTR is {ctr_pct}% vs peer median {peer_ctr_pct}%. "
                    f"Shall I refresh your photos + post to recover? Reply YES.")
        cta = "YES/STOP"
        rationale = (f"Perf dip: views {direction} {delta_v_pct}%, CTR {ctr_pct}% vs peer "
                     f"{peer_ctr_pct}%. Loss-aversion framing with peer benchmark.")

    elif kind == "perf_spike":
        body = (f"{prefix}, good news — your profile views spiked "
                f"{delta_v_pct}% this week to {views} views, calls up {delta_c_pct}%. "
                f"Want me to run a quick offer ({offer_title or 'special deal'}) "
                f"while this traffic is high? Reply YES.")
        cta = "YES/STOP"
        rationale = (f"Perf spike: +{delta_v_pct}% views, +{delta_c_pct}% calls. "
                     f"Momentum framing with offer CTA.")

    elif kind == "competitor_opened":
        body = (f"Heads up {prefix} — a new {slug.rstrip('s')} just listed on Google Maps "
                f"near {locality}. You have {views} views and {lapsed} lapsed customers "
                f"who haven't returned. Want me to send them a re-engagement offer "
                f"({offer_title or 'personalised deal'}) before they switch? Reply YES.")
        cta = "YES/STOP"
        rationale = ("Competitor threat + lapsed customer count for loss-aversion. "
                     "Real offer anchor, locality-specific.")

    elif kind == "festival_upcoming":
        event = payload.get("event_name", "the upcoming festival")
        body = (f"{prefix}, {event} is coming up! "
                f"With {views} profile views in the last 30 days, "
                f"this is a great time to push a festive special. "
                f"I have a draft offer ready ({offer_title or 'festival deal'}). "
                f"Shall I post it? Reply YES.")
        cta = "YES/STOP"
        rationale = f"Festival: {event}. Using {views} views + ready-draft framing."

    elif kind == "dormant_with_vera":
        last_seen = payload.get("last_message_days_ago", 14)
        stale = "stale_posts" in str(signals)
        extra = " Aapki profile pe naya post bhi nahi hai kaafi din se." if (hi_en and stale) else (
            " Your profile also has no recent posts." if stale else "")
        body = (f"{prefix}, it's been {last_seen} days since we last connected.{extra} "
                f"Your profile has {views} views — a quick update could unlock more calls. "
                f"Want me to post something fresh today? Reply YES.")
        cta = "YES/STOP"
        rationale = (f"Dormant {last_seen}d. Stale signals={stale}. "
                     f"Gentle re-engagement with specific metric.")

    elif kind == "milestone_reached":
        milestone = payload.get("milestone_label", f"crossed {peer_reviews} reviews")
        body = (f"Congrats {prefix}! You've {milestone}. "
                f"Your CTR is now {ctr_pct}% — higher than {peer_ctr_pct}% peer median. "
                f"Want me to publish a Thank-You post to keep momentum going? Reply YES.")
        cta = "YES/STOP"
        rationale = "Milestone celebration + CTR vs peer benchmark as social proof."

    elif kind == "review_theme_emerged":
        theme = payload.get("theme", "wait time")
        count = payload.get("count", 3)
        body = (f"{prefix}, I noticed {count} recent reviews mention '{theme}'. "
                f"Want me to draft a response template and update your profile "
                f"to address this proactively? Reply YES.")
        cta = "YES/STOP"
        rationale = f"Review theme '{theme}' from {count} reviews. Reciprocity + action hook."

    elif kind in ("renewal_due", "subscription_expiring"):
        body = (f"{prefix}, your magicpin subscription has {days_left} days left. "
                f"With {views} monthly views and {calls} calls coming through, "
                f"renewal keeps this pipeline active. Want me to send you the renewal link? "
                f"Reply YES.")
        cta = "YES/STOP"
        rationale = (f"Renewal in {days_left}d. Anchored on {views} views + {calls} calls ROI.")

    elif kind == "curious_ask_due":
        ask = payload.get("question", "What's the most-asked question from your customers this week?")
        body = (f"Quick question {prefix} — {ask} "
                f"(Asking because your profile got {views} views recently "
                f"and knowing this helps me tailor your next post.)")
        cta = "open_ended"
        rationale = "Curiosity / asking-the-merchant lever. Opens dialogue, no hard CTA."

    elif kind == "active_planning_intent":
        topic = payload.get("intent_topic", "your request")
        last_msg = payload.get("merchant_last_message", "")
        body = (f"{prefix}, picking up from '{last_msg}' — "
                f"I'm ready to set up '{topic}' for you right now. "
                f"Should I go ahead and push the draft to your profile? Reply YES.")
        cta = "YES/STOP"
        rationale = "Action-mode: echoing merchant's own words, removing friction."

    elif kind in ("category_trend_movement", "trend_signal"):
        trends = category.get("trend_signals", [{}])
        t = trends[0] if trends else {}
        query = t.get("query", "a trending search")
        delta = round((t.get("delta_yoy", 0)) * 100, 0)
        seg = t.get("segment_age", "")
        body = (f"{prefix}, searches for '{query}' are up {delta}% YoY"
                f"{f' among {seg}' if seg else ''} in your area. "
                f"Your profile currently has {views} views. "
                f"Want me to add this as a service tag to capture this traffic? Reply YES.")
        cta = "YES/STOP"
        rationale = f"Trend: '{query}' +{delta}% YoY. Opportunity framing."

    elif kind in ("regulation_change", "compliance_alert"):
        reg = digest_item.get("title", payload.get("regulation", "a new compliance update"))
        source = digest_item.get("source", "regulatory body")
        body = (f"{prefix}, heads up — {source} has issued an update: '{reg}'. "
                f"Want me to check if your profile and offers are compliant? Reply YES.")
        cta = "YES/STOP"
        rationale = "Compliance trigger: urgency + authority source."

    else:
        # Intelligent fallback using top available signal
        if "ctr_below_peer" in str(signals):
            body = (f"{prefix}, your CTR is {ctr_pct}% while peer median "
                    f"for {peer_label} in {locality} is {peer_ctr_pct}%. "
                    f"That's {views} views not converting optimally. "
                    f"Want me to audit your listing and fix the top gaps? Reply YES.")
            rationale = "Fallback: CTR gap vs peer median, loss aversion."
        elif "stale_posts" in str(signals):
            body = (f"{prefix}, your profile has {views} views but no recent posts — "
                    f"fresh content can lift CTR from {ctr_pct}% closer to "
                    f"the {peer_ctr_pct}% peer median. "
                    f"Want me to draft a post now? Reply YES.")
            rationale = "Fallback: stale posts + CTR gap."
        else:
            body = (f"{prefix}, your profile has {views} views and {calls} calls "
                    f"in the last 30 days. "
                    f"CTR is {ctr_pct}% vs peer median {peer_ctr_pct}% for {peer_label} in {locality}. "
                    f"Want me to identify the top improvement? Reply YES.")
            rationale = f"Fallback ({kind}): peer benchmark + specific metrics."
        cta = "YES/STOP"

    return {"body": body, "cta": cta, "send_as": send_as,
            "suppression_key": sup_key, "rationale": rationale}


# ---------------------------------------------------------------------------
# CONTEXT-AWARE REPLY — uses stored merchant/category context
# ---------------------------------------------------------------------------

def compose_reply(conv_id: str, merchant_id: Optional[str],
                  customer_id: Optional[str], message: str, turn: int) -> dict:
    msg_lower = message.lower()

    # 1. OPT-OUT — immediate end
    if is_opt_out(message):
        return {"action": "end",
                "rationale": "Merchant signalled opt-out/not interested. Ending gracefully."}

    # 2. AUTO-REPLY DETECTION — end on first confirmed auto-reply phrase
    if is_auto_reply(message):
        return {"action": "end",
                "rationale": "Auto-reply detected on first occurrence. Exiting to save turns."}

    # 3. SAME MESSAGE TWICE IN A ROW = auto-reply pattern
    conv = conversations.get(conv_id, [])
    merchant_msgs = [m["msg"] for m in conv if m["from"] in ("merchant", "customer")]
    if len(merchant_msgs) >= 2 and merchant_msgs[-1] == merchant_msgs[-2]:
        return {"action": "end",
                "rationale": "Repeated identical message — auto-reply pattern confirmed. Ending."}

    # 4. INTENT TRANSITION — merchant said yes/go/do it → action mode
    commit_words = ["yes", "go ahead", "do it", "ok do it", "sure", "haan", "proceed",
                    "let's do it", "please do", "karo", "bhejo", "send it", "go"]
    if any(w in msg_lower for w in commit_words):
        # Pull context for a specific action response
        merchant = contexts.get(("merchant", merchant_id), {}).get("payload", {}) if merchant_id else {}
        m_name = merchant.get("identity", {}).get("name", "")
        active_offers = [o for o in merchant.get("offers", []) if o.get("status") == "active"]
        offer = active_offers[0].get("title", "") if active_offers else ""
        meta = conv_meta.get(conv_id, {})
        kind = meta.get("trigger_kind", "")

        if kind == "research_digest":
            action_body = (f"Done! I've drafted the patient tip and it's ready to send. "
                           f"{'Offer ' + offer + ' is also live on your profile.' if offer else ''} "
                           f"Anything else?")
        elif kind in ("perf_dip", "perf_spike"):
            action_body = "Done! I've queued a profile photo refresh and drafted a new post to boost your visibility. Check your Google Business Profile in ~24h for the update."
        elif kind == "competitor_opened":
            action_body = (f"On it! I've drafted a win-back message for your lapsed customers"
                           f"{' with the ' + offer + ' offer' if offer else ''}. Sending now. 🎯")
        elif kind == "renewal_due":
            action_body = "Here's your renewal link: [magicpin.com/renew]. Your current stats (views, calls) will carry forward. Let me know if you need anything."
        else:
            action_body = (f"Done! I've pushed the update for {m_name}. "
                           f"{'Active offer: ' + offer + '.' if offer else ''} "
                           f"Koi aur help chahiye? / Anything else?")
        return {"action": "send", "body": action_body, "cta": "open_ended",
                "rationale": "Merchant committed — switching to action execution, no further qualifying."}

    # 5. QUESTION / CURVEBALL — contextual response
    question_words = ["how", "what", "when", "why", "kaise", "kya", "kitna", "?"]
    if any(w in msg_lower for w in question_words):
        merchant = contexts.get(("merchant", merchant_id), {}).get("payload", {}) if merchant_id else {}
        category_slug = merchant.get("category_slug", "")
        category = contexts.get(("category", category_slug), {}).get("payload", {})
        perf = merchant.get("performance", {})
        views = perf.get("views", 0)
        calls = perf.get("calls", 0)

        # Try to give a contextual answer from digest or category voice
        digest = category.get("digest", [])
        if digest and any(d.get("title", "").lower()[:15] in msg_lower for d in digest):
            d = digest[0]
            answer = (f"Based on {d.get('source', 'latest research')}: {d.get('title', '')}. "
                      f"Want me to share the full summary? Reply YES.")
        else:
            answer = (f"Great question! Based on your current stats — {views} views, "
                      f"{calls} calls/month — I'd suggest we focus on "
                      f"{'improving your CTR' if calls < views * 0.02 else 'expanding your offer catalog'}. "
                      f"Want me to draft a specific plan? Reply YES.")
        return {"action": "send", "body": answer, "cta": "YES/STOP",
                "rationale": "Merchant asked a question — answered with context data."}

    # 6. GRACEFUL DEFAULT for anything else
    merchant = contexts.get(("merchant", merchant_id), {}).get("payload", {}) if merchant_id else {}
    perf = merchant.get("performance", {})
    views = perf.get("views", 0)
    active_offers = [o for o in merchant.get("offers", []) if o.get("status") == "active"]
    offer = active_offers[0].get("title", "") if active_offers else ""
    body = (f"Understood! "
            f"{f'Your active offer {offer} is already live. ' if offer else ''}"
            f"Your profile has {views} views this month — "
            f"want me to push a quick update to keep the momentum going? Reply YES.")
    return {"action": "send", "body": body, "cta": "YES/STOP",
            "rationale": "Contextual default: surfaces real views + active offer."}


# ---------------------------------------------------------------------------
# ENDPOINTS
# ---------------------------------------------------------------------------

@app.get("/v1/healthz")
async def healthz():
    counts = {"category": 0, "merchant": 0, "customer": 0, "trigger": 0}
    for (scope, _) in contexts:
        counts[scope] = counts.get(scope, 0) + 1
    return {"status": "ok", "uptime_seconds": int(time.time() - START),
            "contexts_loaded": counts}


@app.get("/v1/metadata")
async def metadata():
    return {
        "team_name": "Team Acceleration",
        "team_members": ["Saksham Gupta"],
        "model": "context-aware-heuristic-v2",
        "approach": "Trigger-kind routing with full 4-context injection; opt-out + auto-reply detection; action-mode on merchant commit",
        "contact_email": "saksham77779@gmail.com",
        "version": "2.0.0",
        "submitted_at": datetime.utcnow().isoformat() + "Z",
    }


class CtxBody(BaseModel):
    scope: str
    context_id: str
    version: int
    payload: dict[str, Any]
    delivered_at: str


@app.post("/v1/context")
async def push_context(body: CtxBody):
    key = (body.scope, body.context_id)
    cur = contexts.get(key)
    if cur and cur["version"] >= body.version:
        return {"accepted": False, "reason": "stale_version", "current_version": cur["version"]}
    contexts[key] = {"version": body.version, "payload": body.payload}
    return {"accepted": True, "ack_id": f"ack_{body.context_id}_v{body.version}",
            "stored_at": datetime.utcnow().isoformat() + "Z"}


class TickBody(BaseModel):
    now: str
    available_triggers: list[str] = []


@app.post("/v1/tick")
async def tick(body: TickBody):
    actions = []
    seen_merchants = set()  # one action per merchant per tick

    for trg_id in body.available_triggers:
        # Try both key variants: stored by id or by context_id
        trg_data = contexts.get(("trigger", trg_id))
        if not trg_data:
            continue
        trg = trg_data["payload"]

        merchant_id = trg.get("merchant_id")
        if not merchant_id or merchant_id in seen_merchants:
            continue

        merchant_data = contexts.get(("merchant", merchant_id))
        if not merchant_data:
            continue
        merchant = merchant_data["payload"]

        cat_slug = merchant.get("category_slug", "")
        cat_data = contexts.get(("category", cat_slug))
        if not cat_data:
            continue
        category = cat_data["payload"]

        customer_id = trg.get("customer_id")
        customer = None
        if customer_id:
            cust_data = contexts.get(("customer", customer_id))
            if cust_data:
                customer = cust_data["payload"]

        comp = compose(category, merchant, trg, customer)
        conv_id = f"conv_{merchant_id}_{trg_id}"

        # Store conversation metadata for context-aware replies
        conv_meta[conv_id] = {
            "merchant_id": merchant_id,
            "customer_id": customer_id,
            "category_slug": cat_slug,
            "trigger_kind": trg.get("kind", ""),
            "trigger_id": trg_id,
        }

        actions.append({
            "conversation_id": conv_id,
            "merchant_id": merchant_id,
            "customer_id": customer_id,
            "send_as": comp["send_as"],
            "trigger_id": trg_id,
            "template_name": "vera_context_v2",
            "template_params": [],
            "body": comp["body"],
            "cta": comp["cta"],
            "suppression_key": comp["suppression_key"],
            "rationale": comp["rationale"],
        })
        seen_merchants.add(merchant_id)

    return {"actions": actions}


class ReplyBody(BaseModel):
    conversation_id: str
    merchant_id: Optional[str] = None
    customer_id: Optional[str] = None
    from_role: str
    message: str
    received_at: str
    turn_number: int


@app.post("/v1/reply")
async def reply(body: ReplyBody):
    conv = conversations.setdefault(body.conversation_id, [])
    conv.append({"from": body.from_role, "msg": body.message})
    return handle_reply(
        conv_id=body.conversation_id,
        merchant_id=body.merchant_id,
        customer_id=body.customer_id,
        message=body.message,
        turn=body.turn_number,
        contexts=contexts,
        conversations=conversations,
        conv_meta=conv_meta,
    )
