builddir := build
sourcedir := src
datadir := data
distdir := distribution
linkdir := $(builddir)/lnk

romext := sfc
romfile := $(builddir)/CliffHangerArcade.$(romext)

wladir := tools/wla-dx-9.5-svn
linker := $(builddir)/bin/wlalink
linkflags := -dsr
linkobjectfile := $(linkdir)/linkobjs.lst

assembler := $(builddir)/bin/wla-65816
assemblerflags := -o

spcasm := $(builddir)/bin/wla-spc700
spcflags = -o
spclinkflags := -sb
spclinkobjectfile := $(linkdir)/spclinkobjs.lst

gfxconverter := python3 ./tools/gracon.py

# Allow switching to superfamiconv for faster builds
# Set USE_SUPERFAMICONV=1 environment variable to enable
ifdef USE_SUPERFAMICONV
gfxconverter := python3 ./tools/gfx_converter.py --tool superfamiconv --pad-to-32x32
endif

verify := -verify on
gfx_font_flags := $(verify) -optimize off -palettes 1 -bpp 2 -mode bg
gfx_font4bpp_flags := $(verify) -optimize off -palettes 1 -bpp 4 -mode bg

gfx_bg_flags := $(verify) -optimize on -tilethreshold 15 -palettes 3 -bpp 4 -mode bg
gfx_directcolor_flags := $(verify) -optimize on -directcolor on -tilethreshold 10 -palettes 1 -bpp 8 -mode bg
gfx_video_flags := $(verify) -optimize on -tilethreshold 13 -maxtiles 512 -palettes 8 -bpp 4 -mode bg
gfx_sprite_flags := $(verify) -optimize on -tilethreshold 10 -palettes 2 -bpp 4 -mode sprite

songconverter := python3 ./tools/mod2snes.py

xmlchapterconverter := ./tools/xmlsceneparser.py

animation_converter := python3 ./tools/animationWriter.py

ifdef USE_SUPERFAMICONV
animation_converter := python3 ./tools/animationWriter_sfc.py
endif

brrdir := tools/snesbrr-2006-12-13/src
brrsrc := $(addprefix $(brrdir)/,base/FileStream.cpp base/MemoryStream.cpp base/OptionParser.cpp base/Stream.cpp base/StreamException.cpp brr/BrrCodec.cpp brr/main.cpp)
sound_converter := $(builddir)/bin/snesbrr

RD := $(RM) -r
MD := mkdir -p

empty :=
space := $(empty) $(empty)

asmsource := 65816
asmobj := o
asmheader := h

spcsource := spc700
spcobject := spo
spcbinary := bin

image := png
tile := tiles
spriteanimation := animation

song := mod
spcsong := spcmod

sound := wav
spcsound := brr

sourcefiles := $(sort $(shell find $(sourcedir)/ -type f -name '*.$(asmsource)'))
objects := $(addprefix $(builddir)/,$(patsubst %.$(asmsource), %.$(asmobj), $(sourcefiles)))
configfiles := $(shell find $(sourcedir)/ -type f -name '*.inc' -o -name '*.opcodes' -o -name '*.registers')
scriptfiles := $(shell find $(sourcedir)/ -type f -name '*.inc' -o -name '*.opcodes' -o -name '*.script') $(shell find $(datadir)/ -type f -name '*.inc' -o -name '*.opcodes' -o -name '*.script')
interfacefiles := $(shell find $(sourcedir)/ -type f -name '*.interface')
inheritancefiles := $(shell find $(sourcedir)/ -type f -name '*.inheritance')


chapterfolder := $(datadir)/chapters
eventfolder := $(datadir)/events
scriptmaster := $(chapterfolder)/chapter.include

scripteventxml := xml
chapterscript := script
scripteventxmls := $(sort $(wildcard $(eventfolder)/*.$(scripteventxml)))
chapterscripts := $(scripteventxmls:$(eventfolder)%.$(scripteventxml)=$(chapterfolder)%/chapter.$(chapterscript))
spcsourcefiles := $(shell find $(sourcedir)/ -type f -name '*.$(spcsource)')
spcobjects := $(addprefix $(builddir)/,$(patsubst %.$(spcsource), %.$(spcobject), $(spcsourcefiles)))
spcbin = $(firstword $(addprefix $(builddir)/,$(patsubst %.$(spcsource), %.$(spcbinary), $(spcsourcefiles))))


graphics := $(shell find $(datadir)/ -type f -name '*.gfx_normal.$(image)')
graphics += $(shell find $(datadir)/ -type f -name '*.gfx_font*.$(image)')
converted_graphics := $(sort $(addprefix $(builddir)/,$(patsubst %.$(image), %.$(tile), $(graphics))))

bg_animations := $(shell find $(datadir)/ -type d -name '*.gfx_bg')
bg_animations += $(shell find $(datadir)/ -type d -name '*.gfx_directcolor')
converted_bg_animations := $(sort $(addprefix $(builddir)/,$(addsuffix .$(spriteanimation), $(bg_animations))))
sprite_animations := $(shell find $(datadir)/ -type d -name '*.gfx_sprite')
converted_sprite_animations := $(sort $(addprefix $(builddir)/,$(addsuffix .$(spriteanimation), $(sprite_animations))))

songs := $(shell find $(datadir)/ -type f -name '*.$(song)')
converted_songs := $(addprefix $(builddir)/,$(patsubst %.$(song), %.$(spcsong), $(songs)))

sounds := $(shell find $(datadir)/ -type f -name '*.sfx_normal.$(sound)')
sounds += $(shell find $(datadir)/ -type f -name '*.sfx_loop.$(sound)')
converted_sounds := $(sort $(addprefix $(builddir)/,$(patsubst %.$(sound), %.$(spcsound), $(sounds))))

sfx_normal_flags := -e
sfx_loop_flags := -e -l 0

datafiles := $(converted_graphics) $(converted_sprite_animations) $(converted_bg_animations) $(converted_songs) $(converted_sounds) $(spcbin)
builddirs := $(sort $(dir $(objects) $(datafiles)) $(linkdir))

#link 65816 objects
.PHONY: all clean clean-all chapters check msu
all: $(linkobjectfile) $(linker)
	$(linker) $(linkflags) $(linkobjectfile) $(romfile)
	$(MD) $(distdir)
	cp $(romfile) $(distdir)/CliffHangerArcade.sfc

# Keep executables in build/ so a fresh checkout works without chmod on the source tree.
$(assembler) $(spcasm): $(builddir)/bin/%: $(wladir)/%
	install -D -m755 $< $@

$(linker): $(wladir)/wlalink/wlalink
	install -D -m755 $< $@

$(sound_converter): $(brrsrc) $(wildcard $(brrdir)/*/*.h)
	$(MD) $(@D)
	$(CXX) -include cstring -Os -DNDEBUG -D__fastcall= -D_fileno=fileno -fpermissive -I$(brrdir) $(brrsrc) -o $@

chapters: $(chapterfolder)/chapter_ld_frames.inc

msu build/CliffHangerArcade.msu: chapters
	python3 tools/generate_msu_data_cliff.py $(MSU_FLAGS)

check: all
	python3 -m unittest tools.test_direction_prompts tools.test_msu_video tools.test_msu_pipeline converter.test_event_prompts
	python3 tools/generate_playthrough_tests.py --dry-run >/dev/null

# The layouts and tile IDs are generated together. Only the HUD reads them.
$(builddir)/src/core/move_hud.o: $(builddir)/move-hud/stamp
$(builddir)/move-hud/stamp: tools/move_hud.py
	python3 $< $(@D)
	touch $@

#create necessary directory substructure in build directory
$(builddirs): $(chapterscripts) $(chapterfolder)/chapter_ld_frames.inc
	$(MD) $@

#create 65816 object linkfile
$(linkobjectfile): $(objects)
	$(shell echo "[objects]" > $(linkobjectfile))
	$(foreach obj, $(objects), $(shell echo "$(obj)" >> $(linkobjectfile)))

#compile 65816 assembler sourcefiles
#Static Pattern Rules $(targets): target-pattern: target-prereqs
$(objects): $(builddir)/%.$(asmobj): %.$(asmsource) %.$(asmheader) $(configfiles) $(scriptfiles) $(interfacefiles) $(inheritancefiles) $(datafiles) $(chapterfolder)/chapter_ld_frames.inc $(assembler) | $(builddirs)
	$(assembler) $(assemblerflags) $< $@

#link spc700 objects
$(spcbin): $(spclinkobjectfile) $(linker)
	$(linker) $(spclinkflags) $(spclinkobjectfile) $(spcbin)

#create spc700 object linkfile
$(spclinkobjectfile): $(spcobjects)
	$(shell echo "[objects]" > $(spclinkobjectfile))
	$(foreach obj, $(spcobjects), $(shell echo "$(obj)" >> $(spclinkobjectfile)))

#compile spc700 assembler sourcefiles
$(spcobjects): $(builddir)/%.$(spcobject): %.$(spcsource) $(spcasm) | $(builddirs)
	$(spcasm) $(spcflags) $< $@


#convert graphic files. conversion flags are determined by special string inside filename ".gfx_%." (e.g. fixed8x8.gfx_font.png) and fetched from corresponding variable name ($(gfx_font_flags) in this case)
$(converted_graphics): $(builddir)/%.$(tile): %.$(image) | $(builddirs)
	$(gfxconverter) $($(filter gfx_%, $(subst .,$(space), $@))_flags) -infile $< -outfilebase $(patsubst %.$(tile), %, $@)


#convert pro tracker mod files to custom spcmod format
$(converted_songs): $(builddir)/%.$(spcsong): %.$(song) | $(builddirs)
	$(songconverter) $< $(patsubst %.$(spcsong), %, $@)

#convert wav files to brr sample format
$(converted_sounds): $(builddir)/%.$(spcsound): %.$(sound) $(sound_converter) | $(builddirs)
	$(sound_converter) $($(filter sfx_%, $(subst .,$(space), $@))_flags) $< $@

#convert sprite animation folders to sprite animation file
$(converted_sprite_animations): $(builddir)/%.$(spriteanimation): % | $(builddirs)
	$(animation_converter) -mode sprite -infolder $< -outfile $@

#convert bg animation folders to sprite animation file
$(converted_bg_animations): $(builddir)/%.$(spriteanimation): % | $(builddirs)
	$(animation_converter) $($(filter gfx_%, $(subst .,$(space), $@))_flags) -infolder $< -outfile $@


# IDs depend on the sorted set of XML files. Regenerate them together when
# any timeline, input mapping or compiler changes.
$(chapterscripts): $(chapterfolder)%/chapter.$(chapterscript): $(eventfolder)%.$(scripteventxml) $(xmlchapterconverter) tools/lua_scene_exporter_cliff.py $(scripteventxmls)
	python3 $(xmlchapterconverter) -infile $< -outfolder $(chapterfolder) -appendincludes off

# Replace the parser's append-only lists in stable ID order after all workers
# finish. Incremental builds must never include a chapter more than once.
$(chapterfolder)/chapter_ld_frames.inc: $(chapterscripts) tools/generate_ld_frame_table.py makefile
	@printf '.include "%s"\n' $(chapterscripts) > $(chapterfolder)/chapter.include
	@printf '.include "%s"\n' $(chapterscripts:%.script=%.data) > $(chapterfolder)/chapter_data.include
	python3 tools/generate_ld_frame_table.py --events-dir $(eventfolder) --chapters-dir $(chapterfolder) --output $@

clean:
	$(RD) $(builddir)
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name '*.pyc' -delete 2>/dev/null || true
	@echo "Build artifacts cleaned"

# WLA executables in tools/ are tracked inputs, only build/ copies are disposable.
clean-all: clean
