"""Durable handling of one Kafka record for the Phase 5 workers."""

import json

from confluent_kafka import Consumer, KafkaException
from pydantic import ValidationError

from ingestion.runtime import LOG, MAX_RECORD, kafka_config, topic


class InvalidMessage(ValueError):
    pass


def subscription(group, stream):
    consumer = Consumer(
        kafka_config()
        | {
            "group.id": topic(group),
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
            "auto.offset.reset": "earliest",
            "allow.auto.create.topics": False,
        }
    )
    consumer.subscribe([topic(stream)])
    return consumer


def consume(db, consumer, handler):
    message = consumer.poll(0.15)
    if message is None:
        return
    if message.error():
        raise KafkaException(message.error())
    with db.transaction():
        try:
            with db.transaction():
                raw = message.value()
                if raw is None or len(raw) > MAX_RECORD:
                    raise InvalidMessage("invalid message size")
                try:
                    payload = json.loads(raw)
                except (ValueError, RecursionError) as error:
                    raise InvalidMessage("invalid JSON") from error
                if (
                    not isinstance(payload, dict)
                    or type(payload.get("schema_version")) is not int
                    or payload["schema_version"] != 1
                ):
                    raise InvalidMessage("unsupported schema")
                handler(db, message.key(), payload)
        except (InvalidMessage, ValidationError) as error:
            LOG.warning(
                "rejected topic=%s offset=%s type=%s",
                message.topic(),
                message.offset(),
                type(error).__name__,
            )
            db.execute(
                "INSERT INTO rejected_messages (source,partition_id,position,reason) VALUES (%s,%s,%s,%s) "
                "ON CONFLICT DO NOTHING",
                (
                    message.topic(),
                    message.partition(),
                    message.offset(),
                    type(error).__name__,
                ),
            )
    for partition in consumer.commit(message=message, asynchronous=False):
        if partition.error:
            raise KafkaException(partition.error)
