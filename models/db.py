import logging
from MySQLdb.cursors import DictCursor, Cursor
from flask_mysqldb import MySQL

logger = logging.getLogger(__name__)
mysql  = MySQL()


def get_cursor(dictionary: bool = True):
    """
    Returns a fresh cursor from the active MySQL connection.

    Args:
        dictionary: If True (default), rows are returned as dicts.
                    If False, rows are returned as tuples.

    Raises:
        RuntimeError: If the database connection is unavailable.
    """
    try:
        cursor_class = DictCursor if dictionary else Cursor
        return mysql.connection.cursor(cursor_class)
    except Exception as e:
        logger.error("Failed to get DB cursor: %s", e)
        raise RuntimeError("Database connection unavailable.") from e


def close_cursor(cur):
    """
    Safely closes a cursor. Logs a warning if closure fails.
    Always call this in a finally block.
    """
    if cur is None:
        return
    try:
        cur.close()
    except Exception as e:
        logger.warning("Failed to close cursor: %s", e)


def commit():
    """
    Commits the current transaction.
    Automatically rolls back if the commit fails.

    Raises:
        Exception: Re-raises the original commit error after rollback.
    """
    try:
        mysql.connection.commit()
    except Exception as e:
        logger.error("Commit failed, rolling back: %s", e)
        rollback()
        raise


def rollback():
    """
    Rolls back the current transaction.
    Should be called in except blocks after a failed write operation.
    """
    try:
        mysql.connection.rollback()
    except Exception as e:
        logger.error("Rollback also failed: %s", e)