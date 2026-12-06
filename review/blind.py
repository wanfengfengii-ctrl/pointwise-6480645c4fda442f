from intake.reveals import read_revealed_sources
from intake.view import resolve_selection
from review.eligibility import Eligibility, evaluate_blind_eligibility, read_recognized_sources
from review.receipts import commit_first_receipt, review_outcome, save_pending_review, save_rejected_review
from room import Deferred


def recognized_sources_with_grants(db, view, reviewer):
    snapshot = read_recognized_sources(db, view.packet.envelope.previous_round_id, reviewer)
    grants = read_revealed_sources(db, view.packet.received_id, reviewer)
    return snapshot | grants


def submit_blind_review(db, request, view, *, pending_sources=None):
    selection = resolve_selection(view, request.aliases)
    recognized = recognized_sources_with_grants(db, view, request.reviewer)
    if pending_sources is not None:
        # An in-flight reveal would add one of these sources to this reviewer's
        # recognized set. Decide now only when both possible verdicts agree.
        current = evaluate_blind_eligibility(view, selection, recognized)
        future = evaluate_blind_eligibility(view, selection, recognized | pending_sources)
        if current is not future:
            raise Deferred('reveal_in_flight',
                           'The blind review waits for an in-flight reveal that could change its verdict')
        eligibility = current
    else:
        eligibility = evaluate_blind_eligibility(view, selection, recognized)
    if eligibility is Eligibility.ACCEPTED:
        receipt = commit_first_receipt(db, request, view)
        return review_outcome(request.request_id, 'accepted', receipt)
    if eligibility is Eligibility.PENDING:
        return save_pending_review(db, request)
    return save_rejected_review(db, request)
