"""Replay navigation contracts. No concrete player, analytics page or shell imports."""
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class ReplayState:
    path: Path | None
    digest: str | None
    position_ms: int
    end_ms: int
    pending: bool  # Initial content is not published yet.
    loading: bool  # Background indices may still be loading after publication.
    generation: int

    def matches(self, path, digest):
        return bool(not self.pending and self.path is not None and digest
                    and self.path == Path(path).absolute() and self.digest == digest)


class ReplayPort(Protocol):
    def replay_state(self) -> ReplayState: ...
    def open_replay(self, path): ...
    def seek_navigation(self, ms, *, on_done) -> bool: ...
    def cancel_navigation(self, on_done): ...
    def focus_replay_unit(self, unit) -> bool: ...
    def focus_replay_position(self, position): ...
    def focus_replay_player(self, player_id, loss): ...


@dataclass(frozen=True)
class ReplayBinding:
    player: ReplayPort | None
    generation: int | None

    @classmethod
    def capture(cls, player):
        return cls(player, player.replay_state().generation if player is not None else None)

    def current(self, player):
        return player is self.player and (player is None or player.replay_state().generation == self.generation)


@dataclass(frozen=True)
class Jump:
    path: Path
    digest: str
    ms: int
    unit: int | None
    position: tuple[float, float] | None
    player_id: int | None
    loss: tuple[int, int] | None


class ReplayBridge:
    """One verification → load → seek at a time. The owner supplies the polling clock."""
    def __init__(self, current, activate, unavailable):
        self.current = current
        self.activate = activate
        self.unavailable = unavailable
        self.waiting = False
        self.target = self.binding = self.callback = None

    def cancel(self):
        callback, binding = self.callback, self.binding
        self.waiting = False
        self.target = self.binding = self.callback = None
        if callback is not None and binding.current(self.current()):
            binding.player.cancel_navigation(callback)

    def request(self, row, ms, unit, *, position=None, player_id=None, loss=None):
        self.cancel()
        self.target = Jump(Path(row['path']).absolute(), row['digest'], int(ms), unit, position, player_id, loss)
        self.binding = ReplayBinding.capture(self.current())

    def verified(self, digest):
        target = self.target
        if target is None or target.digest != digest or not self.binding.current(self.current()):
            self.cancel()
            return False
        player = self.activate()
        if target is not self.target:
            return False
        if player is None or player.replay_state().pending:
            self.cancel()
            self.unavailable('busy')
            return False
        if not player.replay_state().matches(target.path, target.digest):
            player.open_replay(target.path)
        self.binding = ReplayBinding.capture(player)
        self.waiting = True
        return self.poll()

    def poll(self):
        """Return True only while awaiting the initial publish of our own file."""
        target, binding = self.target, self.binding
        if not self.waiting or target is None:
            return False
        player = self.current()
        if player is None or not binding.current(player):
            self.cancel()
            return False
        state = player.replay_state()
        if state.pending:
            return True
        if not state.matches(target.path, target.digest) or not 0 <= target.ms <= state.end_ms:
            self.cancel()
            self.unavailable('time')
            return False

        def done(actual):
            if self.callback is not done:
                return
            self.target = self.binding = self.callback = None
            if (actual != target.ms or not binding.current(self.current())
                    or not player.replay_state().matches(target.path, target.digest)):
                return
            player.focus_replay_player(target.player_id, target.loss)
            if target.unit is not None and player.focus_replay_unit(target.unit):
                return
            if target.position is not None or target.loss is not None or target.unit is not None:
                player.focus_replay_position(target.position)

        self.waiting = False
        self.callback = done
        if not player.seek_navigation(target.ms, on_done=done) and self.callback is done:
            done(None)
            self.unavailable('time')
        return False
