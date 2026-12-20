from __future__ import annotations

import re
import socket
import ssl
import threading
import time
import uuid

from PySide6.QtCore import QObject, Signal

from hwgdreqs.config import LEVEL_ID_PATTERN, COMMA_LEVEL_ID_PATTERN, TWITCH_IRC_HOST, TWITCH_IRC_PORT
from hwgdreqs.gdbrowser import fetch_level_normalized, placeholder_level_data, GDBrowserError, LevelNotFoundError, LevelFetchTimeoutError, PotentiallyUnlistedError
from hwgdreqs.logging_service import get_logger
from hwgdreqs.queue_manager import QueueManager
from hwgdreqs.twitch_auth import TwitchSession, check_twitch_follower


LEVEL_RE = re.compile(LEVEL_ID_PATTERN)
COMMA_LEVEL_RE = re.compile(COMMA_LEVEL_ID_PATTERN)
logger = get_logger()


class TwitchChatWorker(QObject):
    message_received = Signal(str, str, str)
    level_detected = Signal(str, str)
    status_changed = Signal(str)
    connection_failed = Signal(str)
    auth_failed = Signal()

    def __init__(
        self,
        session: TwitchSession,
        queue: QueueManager,
        *,
        queue_command_enabled: bool = False,
    ) -> None:
        super().__init__()
        self._session = session
        self._queue = queue
        self._queue_command_enabled = queue_command_enabled
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._socket: socket.socket | None = None

    @property
    def queue_command_enabled(self) -> bool:
        return self._queue_command_enabled

    @queue_command_enabled.setter
    def queue_command_enabled(self, enabled: bool) -> None:
        self._queue_command_enabled = enabled

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        sock = self._socket
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def _run(self) -> None:
        channel = (self._queue.twitch_bot_channel_name or self._session.login).lower()
        try:
            raw_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            raw_socket.settimeout(30)
            context = ssl.create_default_context()
            self._socket = context.wrap_socket(raw_socket, server_hostname=TWITCH_IRC_HOST)
            self._socket.connect((TWITCH_IRC_HOST, TWITCH_IRC_PORT))
            sock = self._socket
            sock.send(
                f"PASS oauth:{self._session.access_token}\r\n".encode("utf-8")
            )
            sock.send(f"NICK {self._session.login}\r\n".encode("utf-8"))
            sock.send(b"CAP REQ :twitch.tv/tags\r\n")
            sock.send(f"JOIN #{channel}\r\n".encode("utf-8"))
            self.status_changed.emit(f"Connected to #{channel}")
        except OSError as exc:
            self.connection_failed.emit(str(exc))
            return

        buffer = ""
        while not self._stop_event.is_set():
            try:
                data = self._socket.recv(4096)
                if not data:
                    break
                buffer += data.decode("utf-8", errors="replace")
                while "\r\n" in buffer:
                    line, buffer = buffer.split("\r\n", 1)
                    self._handle_line(line)
            except socket.timeout:
                try:
                    self._socket.send(b"PING :tmi.twitch.tv\r\n")
                except OSError:
                    break
            except OSError:
                if not self._stop_event.is_set():
                    self.connection_failed.emit("Chat connection lost.")
                break

        self.status_changed.emit("Chat disconnected")

    def _handle_line(self, line: str) -> None:
        try:
            if "Login authentication failed" in line:
                self.auth_failed.emit()
                self._stop_event.set()
                return

            if line.startswith("PING"):
                try:
                    self._socket.send(b"PONG :tmi.twitch.tv\r\n")
                except OSError:
                    pass
                return

            if "PRIVMSG" not in line:
                return

            tags = {}
            if line.startswith("@"):
                tags_part, rest_line = line[1:].split(" ", 1)
                for tag in tags_part.split(";"):
                    if "=" in tag:
                        k, v = tag.split("=", 1)
                        tags[k] = v

            match = re.match(
                r"(?:@[^ ]+ )?:([^!]+)!.* PRIVMSG #[^ ]+ :(.*)",
                line,
            )
            if not match:
                return

            username, message = match.group(1), match.group(2)
            color = tags.get("color", "")
            self.message_received.emit(username, message, color)

            # Record chat message for API
            try:
                msg_id = tags.get("id") or str(uuid.uuid4())
                display_name = tags.get("display-name") or username
                tmi_ts = tags.get("tmi-sent-ts")
                try:
                    ts = int(int(tmi_ts) / 1000) if tmi_ts else int(time.time())
                except (ValueError, TypeError):
                    ts = int(time.time())

                raw_badges = tags.get("badges", "")
                badges_list = []
                if raw_badges:
                    for b in raw_badges.split(","):
                        b_name = b.split("/")[0].strip()
                        if b_name and b_name not in badges_list:
                            badges_list.append(b_name)

                bits = 0
                if "bits" in tags:
                    try:
                        bits = int(tags["bits"])
                    except (ValueError, TypeError):
                        bits = 0

                from hwgdreqs.api_server import add_chat_message
                add_chat_message("twitch", {
                    "id": str(msg_id),
                    "text": message,
                    "author": username,
                    "display_name": display_name,
                    "timestamp": ts,
                    "badges": badges_list,
                    "color": color,
                    "bits": bits,
                })
            except Exception:
                pass

            # see tags
            user_id = tags.get("user-id", "")
            channel = (self._queue.twitch_bot_channel_name or self._session.login).lower()
            # is_broadcaster checks if the chatter is the owner of the channel we are in
            is_broadcaster = (username.lower() == channel) or (not self._queue.twitch_bot_channel_name and user_id == self._session.user_id)
            
            badges = tags.get("badges", "")
            is_mod = is_broadcaster or (tags.get("mod") == "1") or ("moderator/" in badges)
            is_sub = is_broadcaster or (tags.get("subscriber") == "1") or ("subscriber/" in badges) or ("founder/" in badges)
            is_vip = is_broadcaster or ("vip/" in badges)
            
            custom_reward_id = tags.get("custom-reward-id", "")

            if not self._handle_commands(username, message):
                self._scan_for_levels(
                    username,
                    message,
                    user_id=user_id,
                    is_broadcaster=is_broadcaster,
                    is_mod=is_mod,
                    is_sub=is_sub,
                    is_vip=is_vip,
                    custom_reward_id=custom_reward_id,
                )
        except Exception:
            # H4 fix: previously silently swallowed, hiding real bugs in chat
            # processing with no trace in the logs. Log with traceback instead.
            logger.exception(f"Error handling Twitch chat line: {line!r}")

    def _scan_for_levels(
        self,
        requester: str,
        message: str,
        *,
        user_id: str = "",
        is_broadcaster: bool = False,
        is_mod: bool = False,
        is_sub: bool = False,
        is_vip: bool = False,
        custom_reward_id: str = "",
    ) -> None:
        # see restrictions
        if self._queue.twitch_subs_only and not is_sub and not is_mod and not is_broadcaster:
            return
        if self._queue.twitch_vip_only and not is_vip and not is_mod and not is_broadcaster:
            return
        if self._queue.twitch_followers_only and not is_mod and not is_broadcaster:
            if user_id:
                if not check_twitch_follower(self._session, user_id):
                    return
            else:
                return

        reward_matches = False
        if self._queue.twitch_reward_id and custom_reward_id == self._queue.twitch_reward_id:
            reward_matches = True

        if self._queue.twitch_reward_only and not reward_matches:
            return

        matches = []
        for m in LEVEL_RE.finditer(message):
            matches.append((m.start(), m.group(1)))
        for m in COMMA_LEVEL_RE.finditer(message):
            matches.append((m.start(), m.group(1).replace(",", "")))

        matches.sort(key=lambda x: x[0])
        
        level_ids = []
        for _, lid in matches:
            if lid not in level_ids:
                level_ids.append(lid)

        if level_ids:
            if self._queue.punishment_system_enabled:
                non_punished_ids = []
                for level_id in level_ids:
                    punished, count = self._queue.record_level_submission(requester, level_id)
                    if punished:
                        self._queue.remove_level(level_id)
                        self._queue.blacklist_level(level_id)
                        limit = self._queue.punishment_submission_limit
                        if getattr(self._session, "chat_edit_scope", False):
                            self._send_chat_message(
                                f"[HwGDReqs] @{requester} you are punished for sending ID more than {limit} times, deleted the level and do not submit again for this stream"
                            )
                        self.status_changed.emit(f"Punished @{requester} for sending level {level_id} {count} times")
                    else:
                        non_punished_ids.append(level_id)
                level_ids = non_punished_ids
                if not level_ids:
                    return
            if self._queue.is_on_cooldown(requester):
                remaining = self._queue.get_remaining_cooldown(requester)
                self._maybe_send(
                    "cooldown",
                    f"[HwGDReqs] @{requester}, you're on cooldown for {remaining} more second{'s' if remaining != 1 else ''}."
                )
                return
            
            # see priority
            priority = False
            if reward_matches and self._queue.twitch_reward_priority:
                priority = True
            elif is_broadcaster:
                if self._queue.twitch_sub_priority or self._queue.twitch_vip_priority or self._queue.twitch_mod_priority:
                    priority = True
            elif is_mod and self._queue.twitch_mod_priority:
                priority = True
            elif is_vip and self._queue.twitch_vip_priority:
                priority = True
            elif is_sub and self._queue.twitch_sub_priority:
                priority = True

            added_any = False
            for level_id in level_ids:
                self.level_detected.emit(requester, level_id)
                if self._enqueue_level(requester, level_id, message, priority=priority, requester2=user_id):
                    added_any = True

            if added_any:
                self._queue.update_cooldown(requester)

    def _handle_commands(self, requester: str, message: str) -> bool:

        parts = message.strip().split()
        if not parts:
            return False
        
        command = parts[0].lower()
        
        if command == self._queue.command_del.lower() and len(parts) >= 2:
            level_id = parts[1]
            logger.info(f"!del command from {requester}: level_id={level_id}")
            self._delete_level_command(requester, level_id)
            return True
        
        if command == self._queue.command_replace.lower() and len(parts) >= 3:
            old_level_id = parts[1]
            new_level_id = parts[2]
            logger.info(f"!replace command from {requester}: {old_level_id} -> {new_level_id}")
            self._replace_level_command(requester, old_level_id, new_level_id, message)
            return True

        if command == self._queue.command_queue.lower() and self._queue_command_enabled:
            logger.info(f"!queue command from {requester}")
            self._queue_command()
            return True
        
        if command == self._queue.command_whereami.lower() and self._queue_command_enabled:
            logger.info(f"!whereami command from {requester}")
            self._whereami_command(requester)
            return True

        if command == self._queue.command_commands.lower():
            logger.info(f"!commands command from {requester}")
            self._commands_command(requester)
            return True
        
        return False

    def _format_queue_message(self) -> str:
        levels = self._queue.levels
        if not levels:
            return "[HwGDReqs] Queue is empty."
        parts = []
        for index, entry in enumerate(levels, start=1):
            platform_tag = "" if entry.platform == "twitch" else f" ({'YT' if entry.platform == 'youtube' else entry.platform.upper()})"
            parts.append(f"{index}) {entry.name} from @{entry.requester}{platform_tag}")
        text = "[HwGDReqs] " + " ".join(parts)
        if len(text) > 500:
            text = text[:497] + "..."
        return text

    def _queue_command(self) -> None:
        levels = self._queue.levels
        if not levels:
            self._maybe_send("queue_empty", "[HwGDReqs] Queue is empty.")
        else:
            self._maybe_send("queue_list", self._format_queue_message())

    def _whereami_command(self, requester: str) -> None:
        levels = self._queue.levels
        requester_lower = requester.lower()
        
        matching_indices = []
        for index, entry in enumerate(levels):
            if entry.requester.lower() == requester_lower:
                matching_indices.append((index, entry))
                
        if not matching_indices:
            self._maybe_send("whereami_empty", "[HwGDReqs] you don't have any levels in the queue.")
            return
            
        first_index, first_entry = matching_indices[0]
        pos = first_index + 1
        name = first_entry.name
        
        if len(matching_indices) > 1:
            more_count = len(matching_indices) - 1
            msg = f"[HwGDReqs] you're in position {pos} with your level '{name}' and {more_count} more"
        else:
            msg = f"[HwGDReqs] you're in position {pos} with your level '{name}'"
            
        self._maybe_send("whereami_pos", msg)

    def _commands_command(self, requester: str) -> None:
        cmds = [
            f"{self._queue.command_del} <id> (Delete a level from your queue)",
            f"{self._queue.command_replace} <id> <new-id> (Replace a level in your queue)",
            f"{self._queue.command_commands} (Show available commands)"
        ]
        if self._queue_command_enabled:
            cmds.extend([
                f"{self._queue.command_queue} (Show the current queue)",
                f"{self._queue.command_whereami} (Show your position in the queue)"
            ])
        
        msg = f"[HwGDReqs] @{requester}, available commands: {', '.join(cmds)}"
        self._maybe_send("commands_list", msg)



    def _send_chat_message(self, message: str) -> None:
        channel = (self._queue.twitch_bot_channel_name or self._session.login).lower()
        safe_message = message.replace("\r", " ").replace("\n", " ")
        if self._queue.twitch_bot_no_prefix:
            safe_message = safe_message.replace("[HwGDReqs] ", "").replace("[HwGDReqs]", "")
        sock = self._socket
        if sock is None:
            return
        try:
            sock.send(
                f"PRIVMSG #{channel} :{safe_message}\r\n".encode("utf-8")
            )
        except OSError:
            pass

    def _maybe_send(self, reply_key: str, message: str) -> None:
        if self._queue.is_reply_enabled(reply_key):
            self._send_chat_message(message)

    def _delete_level_command(self, requester: str, level_id: str) -> None:

        logger.info(f"Attempting to delete level {level_id} from {requester}")
        found = False
        for entry in self._queue.levels:
            if entry.id == level_id and entry.requester.lower() == requester.lower():
                logger.info(f"Found matching level {level_id}, deleting")
                self._queue.remove_level(level_id)
                self.status_changed.emit(f"Deleted level {level_id} requested by {requester}")
                found = True
                return
        if not found:
            logger.warning(f"Level {level_id} not found or not requested by {requester}")
            self._maybe_send(
                "del_not_found",
                f"[HwGDReqs] @{requester}, Level not found or you didn't request it"
            )

    def _replace_level_command(self, requester: str, old_level_id: str, new_level_id: str, message: str) -> None:

        logger.info(f"Attempting to replace level {old_level_id} with {new_level_id} from {requester}")
        levels = self._queue.levels
        old_index = None
        
        for i, entry in enumerate(levels):
            if entry.id == old_level_id and entry.requester.lower() == requester.lower():
                old_index = i
                break
        
        if old_index is None:
            logger.warning(f"Level {old_level_id} not found in queue for {requester}")
            self.status_changed.emit(f"Level {old_level_id} not found in queue for {requester}")
            self._maybe_send(
                "replace_not_found",
                f"[HwGDReqs] @{requester}, Level not found or you didn't request it"
            )
            return
        
        try:
            data = fetch_level_normalized(new_level_id, self._queue.allow_potentially_unlisted)
        except LevelFetchTimeoutError:
            logger.warning(f"Could not fetch new level {new_level_id} (timeout - gdbrowser took too long)")
            self.status_changed.emit(f"Could not fetch new level {new_level_id} (timeout - gdbrowser took too long)")
            return
        except PotentiallyUnlistedError:
            self._maybe_send("unlisted_rejected", f"[HwGDReqs] @{requester} your level might be unlisted, and streamer decided to not play unlisted levels, sorry 3:")
            self.status_changed.emit(f"Rejected potentially unlisted level {new_level_id} from {requester}")
            return
        except LevelNotFoundError:
            logger.warning(f"Level ID {new_level_id} not found on Geometry Dash servers")
            self.status_changed.emit(f"Level ID {new_level_id} not found on Geometry Dash servers")
            return
        except GDBrowserError as e:
            logger.warning(f"Could not fetch new level {new_level_id}: {str(e)}")
            self.status_changed.emit(f"Could not fetch new level {new_level_id}: {str(e)}")
            return

        logger.info(f"Replacing {old_level_id} with {new_level_id}")
        self._queue.replace_level(
            old_level_id,
            level_id=str(data.get("id", new_level_id)),
            name=str(data.get("name", "Unknown")),
            author=str(data.get("author", "Unknown")),
            difficulty=data.get("difficulty", "Unrated"),
            requester=requester,
            message=message,
            description=str(data.get("description", "")),
            length=str(data.get("length", "")),
            large=bool(data.get("large", False)),
            two_player=bool(data.get("twoPlayer", False)),
            disliked=bool(data.get("disliked", False)),
            platform="twitch",
            likes=int(data.get("likes", 0)),
            downloads=int(data.get("downloads", 0)),
            star_count=data.get("star_count"),
            rate_state=data.get("rate_state"),
            version=int(data.get("version", 0)),
            potentially_unlisted=bool(data.get("potentially_unlisted", False)),
        )
        self.status_changed.emit(f"Replaced level {old_level_id} with {new_level_id} for {requester}")

    def _enqueue_level(self, requester: str, level_id: str, message: str, priority: bool = False, requester2: str = "") -> bool:
        if any(e.id == level_id for e in self._queue.levels):
            self._maybe_send("already_in_queue", f"[HwGDReqs] @{requester} your level \"{level_id}\" is already in the queue.")
            return False
            
        if self._queue.max_levels_per_requester > 0 and self._queue.get_requester_level_count(requester) >= self._queue.max_levels_per_requester:
            self._maybe_send("max_levels", f"[HwGDReqs] @{requester} you have reached the maximum number of levels you can request.")
            return False

        try:
            data = fetch_level_normalized(level_id, self._queue.allow_potentially_unlisted)
        except LevelFetchTimeoutError:
            return self._enqueue_placeholder(requester, level_id, message, priority, "timeout - gdbrowser took too long", requester2=requester2)
        except PotentiallyUnlistedError:
            self._maybe_send("unlisted_rejected", f"[HwGDReqs] @{requester} your level might be unlisted, and streamer decided to not play unlisted levels, sorry 3:")
            self.status_changed.emit(f"Rejected potentially unlisted level {level_id} from {requester}")
            return False
        except LevelNotFoundError:
            logger.warning(f"Level ID {level_id} not found on Geometry Dash servers")
            if not self._queue.allow_any_level:
                self.status_changed.emit(f"Level ID {level_id} not found on Geometry Dash servers")
                self._maybe_send("not_found_gd", f"[HwGDReqs] @{requester} level \"{level_id}\" was not found on Geometry Dash servers")
                return False
            return self._enqueue_placeholder(
                requester, level_id, message, priority,
                reason=f"Level ID {level_id} not found on Geometry Dash servers",
                status_text=f"Level ID {level_id} not found on Geometry Dash servers, so added bare ID",
                requester2=requester2,
            )
        except GDBrowserError as e:
            return self._enqueue_placeholder(requester, level_id, message, priority, str(e), requester2=requester2)

        if bool(data.get("potentially_unlisted", False)) and not self._queue.allow_potentially_unlisted:
            self._maybe_send(
                "unlisted_rejected",
                f"[HwGDReqs] @{requester} your level might be unlisted, and streamer decided to not play unlisted levels, sorry 3:"
            )
            self.status_changed.emit(f"Rejected potentially unlisted level {level_id} from {requester}")
            return False

        added = self._queue.add_level(
            level_id=str(data.get("id", level_id)),
            name=str(data.get("name", "Unknown")),
            author=str(data.get("author", "Unknown")),
            difficulty=data.get("difficulty", "Unrated"),
            requester=requester,
            message=message,
            description=str(data.get("description", "")),
            length=str(data.get("length", "")),
            large=bool(data.get("large", False)),
            two_player=bool(data.get("twoPlayer", False)),
            disliked=bool(data.get("disliked", False)),
            platform="twitch",
            likes=int(data.get("likes", 0)),
            downloads=int(data.get("downloads", 0)),
            star_count=data.get("star_count"),
            rate_state=data.get("rate_state"),
            version=int(data.get("version", 0)),
            priority=priority,
            requester2=requester2,
            potentially_unlisted=bool(data.get("potentially_unlisted", False)),
        )
        if added:
            self.status_changed.emit(f"Queued: '{data.get('name')}' by '{data.get('author')}' from '{requester}'")
            spot = len(self._queue.levels)
            for i, entry in enumerate(self._queue.levels):
                if entry.id == level_id and entry.requester == requester:
                    spot = i + 1
                    break
            self._maybe_send("added_to_queue", f"[HwGDReqs] @{requester} your level \"{data.get('name', 'Unknown')}\" by \"{data.get('author', 'Unknown')}\" got added to the queue in #{spot} spot")
        else:
            if not self._queue.requests_enabled:
                pass
            elif requester.lower() in [r.lower() for r in self._queue.blacklist_requesters]:
                pass
            else:
                self._maybe_send("filtered_out", f"[HwGDReqs] @{requester} your level \"{level_id}\" could not be added because of Filters")
        return added

    def _enqueue_placeholder(self, requester: str, level_id: str, message: str, priority: bool, reason: str = "", status_text: str | None = None, requester2: str = "") -> bool:
        """Shared fallback for _enqueue_level: if allow_any_level is on, add
        a bare-ID placeholder entry when the real level data couldn't be
        fetched (timeout / not found / other GDBrowser error); otherwise
        just log and report the failure.
        """
        if not self._queue.allow_any_level:
            logger.warning(f"Failed to fetch level {level_id} ({reason})")
            self._maybe_send("filtered_out", f"[HwGDReqs] @{requester} your level \"{level_id}\" could not be added because of Filters")
            return False
        placeholder = placeholder_level_data(level_id)
        added = self._queue.add_level(
            level_id=level_id,
            name=placeholder["name"],
            author=placeholder["author"],
            difficulty=placeholder["difficulty"],
            requester=requester,
            message=message,
            description=placeholder["description"],
            length=placeholder["length"],
            large=placeholder["large"],
            two_player=placeholder["twoPlayer"],
            disliked=placeholder["disliked"],
            platform="twitch",
            likes=placeholder["likes"],
            downloads=placeholder["downloads"],
            priority=priority,
            requester2=requester2,
        )
        if added:
            self.status_changed.emit(status_text or f"Failed to fetch level ({reason}), so added bare ID")
            spot = len(self._queue.levels)
            for i, entry in enumerate(self._queue.levels):
                if entry.id == level_id and entry.requester == requester:
                    spot = i + 1
                    break
            self._maybe_send("placeholder_added", f"[HwGDReqs] @{requester} your level \"{level_id}\" didnt find the assets, but added anyways to #{spot} spot")
        else:
            if not self._queue.requests_enabled:
                pass
            elif requester.lower() in [r.lower() for r in self._queue.blacklist_requesters]:
                pass
            else:
                self._maybe_send("filtered_out", f"[HwGDReqs] @{requester} your level \"{level_id}\" could not be added because of Filters")
        return added