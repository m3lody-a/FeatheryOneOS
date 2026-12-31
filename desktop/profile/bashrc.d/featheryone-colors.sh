# Apply active Caelestia terminal palette sequences for interactive shells.
case $- in
    *i*)
        if [ -f "${XDG_STATE_HOME:-$HOME/.local/state}/caelestia/sequences.txt" ]; then
            cat "${XDG_STATE_HOME:-$HOME/.local/state}/caelestia/sequences.txt"
        fi
        ;;
esac
