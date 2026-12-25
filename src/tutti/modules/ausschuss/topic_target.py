# SPDX-License-Identifier: AGPL-3.0-or-later
"""Takes a topic from another module into the topic store of the committee (#717).

The card index hands over the honours of a year as a topic "Ehrungen <Jahr>". This module imports
nothing of the card index: it answers the interface the core announces
(``ModuleSpec.topic_target``, ``tutti.topic_requests``). The member who hands it over is noted as
the one who asked for it and needs ``ausschuss.schreiben``; a confidential topic needs the right
for confidential items as well.
"""

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.error_codes import passed_on
from tutti.i18n import _
from tutti.modules.ausschuss.access import CONFIDENTIAL, WRITE
from tutti.modules.ausschuss.common import CommitteeError, Person
from tutti.modules.ausschuss.topics import TopicValues, create_topic
from tutti.topic_requests.kinds import TopicReference, TopicRequest, TopicTarget, TopicTargetError


def accept(db: Session, ctx: GroupContext, request: TopicRequest) -> TopicReference:
    """Creates the topic in the committee of the group.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the member handing the topic over.
    :param request: The topic.
    :return: Where it lives now.
    :raises TopicTargetError: for a value the committee refuses, or a confidential topic without
        the right for it.
    """
    if request.confidential and not ctx.can(CONFIDENTIAL):
        raise TopicTargetError(_("Dafür fehlt das Recht für vertrauliche Punkte."))
    try:
        topic = create_topic(
            db,
            ctx.group,
            TopicValues(
                title=request.title,
                description=request.description,
                requested_by=Person(membership_id=request.membership_id),
                confidential=request.confidential,
            ),
        )
    except CommitteeError as error:
        raise passed_on(TopicTargetError(str(error)), error) from error
    return TopicReference(topic.id, topic.title, "/committee/topics")


TOPIC_TARGET = TopicTarget(permission=WRITE, confidential_permission=CONFIDENTIAL, accept=accept)
