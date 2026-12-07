"""The Grandstand launcher in the toon look (toon redesign handoff,
"Launcher", reference/demo-launcher.css).

The launchpad window mounts these (LaunchTab(toon_look=True) ->
GrandstandView(toon=True)); the classic window keeps the classes beside this
package, so its launcher looks as it did. Each class here subclasses or
stands in for one of those and keeps its signals and methods, so the view,
the party and LaunchTab drive both alike.
"""
from utils import toonkit as tk

tk.look.register("launcher")
