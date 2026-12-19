"""Durable batch state and an atomic claim before a destination send."""

from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern
from pymongo.errors import DuplicateKeyError

from utils.post_copy import CopyError


def collection():
    from utils.func import db

    return db.get_collection('post_copy_batches', read_concern=ReadConcern('majority'),
                             write_concern=WriteConcern('majority'))


class Progress:
    def __init__(self, owner, source, destination, topic):
        self.scope = f'post:{owner}:{source}:{destination}:{topic or 0}'

    def key(self, item):
        group = getattr(item, 'media_group_id', None)
        return f'{self.scope}:album:{group}' if group else f'{self.scope}:message:{item.id}'

    async def previous(self, key):
        return await collection().find_one({'_id': key})

    async def claim(self, key, source_ids):
        try:
            result = await collection().update_one(
                {'_id': key, 'state': {'$exists': False}},
                {'$set': {'state': 'sending', 'source_ids': source_ids}}, upsert=True)
        except DuplicateKeyError as exc:
            raise CopyError('Destination send already recorded or pending; check the destination.') from exc
        if not result.modified_count and result.upserted_id is None:
            raise CopyError('Destination send could not be reserved.')

    async def published(self, key, dest_ids, link, scope):
        result = await collection().update_one(
            {'_id': key, 'state': 'sending'},
            {'$set': {'state': 'published', 'destination_ids': dest_ids, 'link': link, 'scope': scope}})
        if not result.modified_count:
            raise CopyError('Destination receipt could not be recorded; check the destination.')


async def latest(owner):
    return await collection().find_one({'_id': f'latest:{owner}'})


async def save_run(owner, run):
    await collection().replace_one({'_id': f'latest:{owner}'}, run, upsert=True)


async def save_result(owner, mid, result):
    result_write = await collection().update_one({'_id': f'latest:{owner}'},
                                                 {'$set': {f'results.{mid}': result}})
    if not result_write.matched_count:
        raise CopyError('Batch progress could not be recorded.')


async def approved(owner, scope):
    return await collection().find_one({'_id': f'verified:{owner}', 'scope': scope})


async def approve(owner, scope):
    await collection().replace_one({'_id': f'verified:{owner}'},
                                   {'scope': scope}, upsert=True)
