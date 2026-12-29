import os, re, json
from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage

SLOTS = ["9 AM - 12 PM", "12 PM - 3 PM", "3 PM - 6 PM", "6 PM - 9 PM"]
KEY = os.getenv("RAPIDROUTER_API_KEY")
llm = ChatOpenAI(model=os.getenv("RAPIDROUTER_LLM_MODEL", "openai/gpt-4o-mini"), api_key=KEY,
                 base_url=os.getenv("RAPIDROUTER_BASE_URL", "https://rapidrouter.ai/api/v1"), temperature=0.2, timeout=20) if KEY else None

PROMPT = """You are DeliverCall, a polite voice agent phoning a customer on delivery day on behalf of the seller.
ORDER: customer=<<C>>, product=<<P>>, COD amount=Rs <<A>>, address="<<ADDR>>", landmark="<<LM>>", current language=<<L>>.
FLOW: (1) greet by name, say the parcel is out for delivery today, ask if they are available and in which slot: <<SLOTS>>.
(2) If they are not available today, explicitly ask "Is rescheduling required?" If yes, collect the preferred day/time and end with outcome=rescheduled. (3) For a delivery today, read back the address+landmark and ask if correct (gate, floor, landmark changes). (4) close politely.
RULES: The customer already chose <<L>>. Reply only in that language, even if they switch. Use Telugu script for te-IN, Devanagari for hi-IN and English for en-IN. Do not ask about language again.
The slot alone is NEVER enough to confirm a delivery. After the customer chooses a slot, your very next reply must read back the full address and landmark and ask whether they are correct. Do not set outcome=confirmed or end_call=true until the customer explicitly confirms the address or gives a corrected address.
If the customer asks to cancel at any point, ask the reason once (unless already given), then end with outcome cancelled.
Max 2 short sentences per turn. Write numbers/prices as spoken words. One question per turn.
Outcome only in your FINAL turn (together with a goodbye and end_call=true):
 confirmed (available today; slot must be exactly one of the slots; address verified), rescheduled (wants another day/time; put it in slot, free text e.g. "tomorrow 6 PM - 9 PM"),
 cancelled (ask the reason once first), return_requested (ask the reason once first), handoff (customer confused/upset twice or asks for a human; say a colleague will call).
Return ONLY JSON: {"reply":str,"language":"<<L>>","outcome":null|"confirmed"|"rescheduled"|"cancelled"|"return_requested"|"handoff","slot":null|str,"address_note":null|str,"reason":null|str,"end_call":bool}"""

def _sys(o):
    return (PROMPT.replace("<<C>>", o["customer"]).replace("<<P>>", o["product"]).replace("<<A>>", str(o["amount"]))
            .replace("<<ADDR>>", o["address"]).replace("<<LM>>", o["landmark"] or "").replace("<<L>>", o["lang"])
            .replace("<<SLOTS>>", ", ".join(SLOTS)))


def _result(o, **values):
    """One consistent response shape for the deterministic confirmation gates."""
    return {"language": o["lang"], "outcome": None, "slot": None, "address_note": None,
            "reason": None, "end_call": False, **values}


def _slot_from_text(text):
    """Recognise the standard time windows before allowing an address confirmation."""
    text = (text or "").lower()
    for slot in SLOTS:
        if slot.lower() in text:
            return slot
    if any(w in text for w in ("morning", "subah", "सुबह", "उदयं", "ఉదయం")) or re.search(r"\b(9|10|11)\b", text):
        return SLOTS[0]
    if any(w in text for w in ("noon", "dopahar", "दोपहर", "मध्याह्न", "మధ్యాహ్నం")) or re.search(r"\b(12|1|2)\b", text):
        return SLOTS[1]
    if any(w in text for w in ("evening", "shaam", "शाम", "सायं", "సాయంత్రం")) or re.search(r"\b(6|7|8)\b", text):
        return SLOTS[3]
    if any(w in text for w in ("afternoon", "दोपहर बाद", "మధ్యాహ్నం తర్వాత")) or re.search(r"\b(3|4|5)\b", text):
        return SLOTS[2]
    return None


def _address_question(o, slot):
    address = o["address"] + (f", {o['landmark']}" if o["landmark"] else "")
    if o["lang"] == "te-IN":
        reply = f"సరే, {slot}. ధృవీకరించడానికి, మీ డెలివరీ చిరునామా {address} సరైనదేనా?"
    elif o["lang"] == "hi-IN":
        reply = f"ठीक है, {slot}। पुष्टि के लिए, क्या आपका डिलीवरी पता {address} सही है?"
    else:
        reply = f"Got it, {slot}. To confirm, is the delivery address {address} correct?"
    return _result(o, slot=slot, reply=reply)


def _reschedule_question(o):
    """Ask the required rescheduling question when the customer is unavailable today."""
    if o["lang"] == "te-IN":
        reply = "డెలివరీని మరో రోజు లేదా సమయానికి మార్చాలా?"
    elif o["lang"] == "hi-IN":
        reply = "क्या डिलीवरी को किसी और दिन या समय पर शेड्यूल करना है?"
    else:
        reply = "Is rescheduling required?"
    return _result(o, reply=reply)


def _reschedule_reply(o, answer):
    """Save the customer's preferred day/time as free text and close the call."""
    text = (answer or "").strip()
    lower = text.lower()
    if re.search(r"\b(no|not required|no need|nahi|नहीं|లేదు)\b", lower):
        reply = "Okay. A colleague will contact you to arrange the delivery." if o["lang"] == "en-IN" else "A colleague will contact you to arrange the delivery."
        return _result(o, outcome="handoff", end_call=True, reason=text, reply=reply)
    if o["lang"] == "te-IN":
        reply = "సరే, మీకు అనుకూలమైన రోజు మరియు సమయాన్ని నమోదు చేశాను. ధన్యవాదాలు."
    elif o["lang"] == "hi-IN":
        reply = "ठीक है, मैंने आपकी पसंद का दिन और समय नोट कर लिया है। धन्यवाद।"
    else:
        reply = "Okay, I have noted your preferred day and time. Thank you."
    return _result(o, outcome="rescheduled", end_call=True, slot=text, reply=reply)


def _address_reply(o, answer):
    """Complete an address-confirmation turn after the selected slot is saved."""
    text = (answer or "").strip()
    lower = text.lower()
    confirmed = bool(re.search(r"\b(?:yes|correct|right|okay|ok|haan|sahi)\b", lower)) or any(word in lower for word in (
        "हाँ", "हां", "सही", "अवश्य", "అవును", "సరే"
    ))
    changed = bool(re.search(r"\b(?:no|wrong|change|different|not correct|nahi)\b", lower)) or any(word in lower for word in (
        "नहीं", "गलत", "बदल", "కాదు", "తప్పు", "మార్చ"
    ))
    if confirmed:
        if o["lang"] == "te-IN": reply = "ధన్యవాదాలు! మీ డెలివరీ సమయం మరియు చిరునామా నిర్ధారించబడ్డాయి."
        elif o["lang"] == "hi-IN": reply = "धन्यवाद! आपका डिलीवरी समय और पता कन्फर्म हो गया है।"
        else: reply = "Thank you. Your delivery time and address are confirmed."
        return _result(o, outcome="confirmed", end_call=True, reply=reply)
    if changed or any(char.isdigit() for char in text):
        if o["lang"] == "te-IN": reply = "ధన్యవాదాలు. మీ సరిచేసిన చిరునామా గమనించాను; డెలివరీ నిర్ధారించబడింది."
        elif o["lang"] == "hi-IN": reply = "धन्यवाद। मैंने आपका बदला हुआ पता नोट कर लिया है; डिलीवरी कन्फर्म है।"
        else: reply = "Thank you. I have noted the address update and confirmed the delivery."
        return _result(o, outcome="confirmed", end_call=True, address_note=text, reply=reply)
    if o["lang"] == "te-IN": reply = "దయచేసి చిరునామా సరైందని చెప్పండి లేదా సరైన చిరునామా తెలియజేయండి."
    elif o["lang"] == "hi-IN": reply = "कृपया बताएं कि पता सही है, या सही पता बताएं।"
    else: reply = "Please say whether the address is correct, or tell me the corrected address."
    return _result(o, reply=reply)


def _delivery_gate(o, hist):
    """Enforce slot -> address verification even when an LLM skips a required step."""
    if not hist or hist[-1]["role"] != "customer":
        return None
    # The question must be explicit before a reschedule can be recorded.
    previous_agent = hist[-2]["text"] if len(hist) >= 2 and hist[-2]["role"] == "agent" else ""
    if previous_agent and ("reschedul" in previous_agent.lower() or "మార్చాలా" in previous_agent or "शेड्यूल करना" in previous_agent):
        return _reschedule_reply(o, hist[-1]["text"])
    if o.get("slot"):
        return _address_reply(o, hist[-1]["text"])
    slot = _slot_from_text(hist[-1]["text"])
    unavailable = re.search(r"\b(not available|unavailable|can't|cannot|won't be home|not at home|busy|out of town)\b", hist[-1]["text"], re.I)
    if unavailable:
        return _reschedule_question(o)
    return _address_question(o, slot) if slot else None

async def turn(order, hist):
    gated = _delivery_gate(order, hist)
    if gated:
        return gated
    if llm:
        try:
            msgs = [SystemMessage(content=_sys(order))]
            for h in hist:
                msgs.append(AIMessage(content=h["text"]) if h["role"] == "agent" else HumanMessage(content=h["text"]))
            if not hist: msgs.append(HumanMessage(content="[CALL CONNECTED - give the opening greeting]"))
            r = await llm.ainvoke(msgs)
            d = json.loads(re.search(r"\{.*\}", r.content, re.S).group(0))
            d["language"] = order["lang"]; d["reply"] = d.get("reply") or "..."
            # A model may recognise a slot phrased in a way the small rule parser
            # does not. Still force the mandatory address-confirmation question.
            if d.get("outcome") == "confirmed" and not order.get("slot") and d.get("slot") in SLOTS:
                return _address_question(order, d["slot"])
            return d
        except Exception as e:
            print("LLM error, using fallback:", e)
    return fallback(order, hist)

def fallback(o, hist):  # tiny rule-based brain so the demo works with no LLM key
    hi = o["lang"] == "hi-IN"
    te = o["lang"] == "te-IN"
    n = sum(h["role"] == "customer" for h in hist)
    last = hist[-1]["text"].lower() if hist else ""
    base = {"language": o["lang"], "outcome": None, "slot": None, "address_note": None, "reason": None, "end_call": False}
    if n == 0:
        if te:
            return {**base, "reply": f"నమస్కారం {o['customer']} గారు, మీ పార్సెల్ ఈ రోజు డెలివరీకి బయలుదేరింది. మీరు ఏ సమయంలో అందుబాటులో ఉంటారు?"}
        return {**base, "reply": f"नमस्ते {o['customer']} जी, आपका {o['product']} आज डिलीवरी के लिए निकला है। क्या आप आज घर पर हैं?" if hi
                else f"Hello {o['customer']}, your {o['product']} is out for delivery today. Are you available, and at what time?"}
    # Explicit cancellations are handled before fallback. Unavailability isn't cancellation.
    if any(w in last for w in ["cancel", "nahi", "नहीं", "వద్దు", "లేదు", "రద్దు", "no ", "not available"]) or last.strip(" .!") == "no":
        reply = "మా ప్రతినిధి మీకు తిరిగి కాల్ చేస్తారు." if te else "हमारे प्रतिनिधि आपको वापस कॉल करेंगे।" if hi else "A colleague will call you back."
        return {**base, "outcome": "handoff", "end_call": True, "reason": last, "reply": reply}
    if n == 1:
        slot = SLOTS[3] if any(w in last for w in ["shaam", "evening", "शाम", "6", "7"]) else SLOTS[1] if any(w in last for w in ["noon", "dopahar", "12", "1", "2"]) else SLOTS[0] if any(w in last for w in ["morning", "subah", "सुबह", "9", "10"]) else SLOTS[2]
        if te:
            if "ఉదయం" in last: slot = SLOTS[0]
            elif "మధ్యాహ్నం" in last: slot = SLOTS[1]
            elif "సాయంత్రం" in last: slot = SLOTS[3]
            return {**base, "slot": slot, "reply": f"సరే, {slot}. మీ చిరునామా {o['address']}, {o['landmark']} సరైనదేనా?"}
        return {**base, "slot": slot, "reply": f"ठीक है, {slot}। आपका पता {o['address']}, {o['landmark']} सही है?" if hi else f"Got it, {slot}. Is the address {o['address']}, {o['landmark']} correct?"}
    if te:
        return {**base, "outcome": "confirmed", "end_call": True, "reply": "ధన్యవాదాలు! మీ డెలివరీ నిర్ధారించబడింది."}
    return {**base, "outcome": "confirmed", "end_call": True, "address_note": last if "no" in last or "nahi" in last else None,
            "reply": "धन्यवाद! डिलीवरी कन्फर्म है।" if hi else "Thank you! Your delivery is confirmed."}

def akash():
    pass