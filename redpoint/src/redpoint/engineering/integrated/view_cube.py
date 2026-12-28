"""Small camera-aware orientation cube; aircraft x points aft, z points up."""
import math
import tkinter as tk

VIEW_ANGLES = {
    "iso": (24., -58.), "top": (90., -90.), "bottom": (-90., -90.),
    "side": (0., -90.), "left": (0., -90.), "right": (0., 90.),
    "front": (0., 180.), "rear": (0., 0.),
}
OPPOSITE = {"front":"rear", "rear":"front", "left":"right", "right":"left", "top":"bottom", "bottom":"top"}
FACES = (
    ("front", (-1,0,0), ((-1,-1,-1),(-1,1,-1),(-1,1,1),(-1,-1,1))),
    ("rear", (1,0,0), ((1,-1,-1),(1,1,-1),(1,1,1),(1,-1,1))),
    ("left", (0,-1,0), ((-1,-1,-1),(1,-1,-1),(1,-1,1),(-1,-1,1))),
    ("right", (0,1,0), ((-1,1,-1),(1,1,-1),(1,1,1),(-1,1,1))),
    ("top", (0,0,1), ((-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1))),
    ("bottom", (0,0,-1), ((-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1))),
)


class ViewCube(tk.Canvas):
    def __init__(self, master, preview):
        super().__init__(master, width=112, height=116, highlightthickness=0, background="white")
        self.preview = preview
        self.configure(cursor="hand2")
        self.bind("<Button-1>", self.select_face)
        self.bind("<Button-3>", lambda event:self.select_face(event, opposite=True))

    def select_face(self, event, opposite=False):
        items = self.find_overlapping(event.x, event.y, event.x, event.y)
        for item in reversed(items):
            face = next((t[5:] for t in self.gettags(item) if t.startswith("face:")), None)
            if face:
                self.preview.set_view(OPPOSITE.get(face, face) if opposite else face)
                return "break"

    def refresh(self, _event=None):
        self.delete("all")
        elevation, azimuth, roll = (math.radians(v) for v in
                                  (self.preview.axes.elev, self.preview.axes.azim, self.preview.axes.roll))
        view = (math.cos(elevation)*math.cos(azimuth), math.cos(elevation)*math.sin(azimuth), math.sin(elevation))
        right = (-math.sin(azimuth), math.cos(azimuth), 0)
        up = (-math.sin(elevation)*math.cos(azimuth), -math.sin(elevation)*math.sin(azimuth), math.cos(elevation))
        dot = lambda a,b:sum(x*y for x,y in zip(a,b))
        def project(point):
            x,y = dot(point,right), dot(point,up)
            return 56+24*(x*math.cos(roll)+y*math.sin(roll)), 52-24*(-x*math.sin(roll)+y*math.cos(roll))
        for name, normal, points in sorted(FACES, key=lambda f:dot(f[1],view)):
            if dot(normal,view) < 1e-8:
                continue
            coords = [v for point in points for v in project(point)]
            tag = "face:"+name
            self.create_polygon(coords, fill="#e8eef5" if name in {"top","bottom"} else "#d0dce9",
                                outline="#60758c", tags=(tag,))
            x,y = project(normal)
            self.create_text(x,y,text=name.capitalize(),font=("TkDefaultFont",8),tags=(tag,))
        self.create_text(56,103,text="Iso",fill="#234d75",tags=("face:iso",))
