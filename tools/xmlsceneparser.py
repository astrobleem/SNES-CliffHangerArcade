#!/usr/bin/env python3

__author__ = "Matthias Nagler <matt@dforce.de>"
__url__ = ("dforce3000", "dforce3000.de")
__version__ = "0.1"

'''
Compile Cliff Hanger XML timelines to SNES event tables.
'''

import os
import sys
import logging
import xml.dom.minidom
import subprocess
import xml.etree.ElementTree as ET

if __package__:
  from .lua_scene_exporter_cliff import FRAMERATE, INPUT_MASK, SCENE_ABBREVS
else:
  from lua_scene_exporter_cliff import FRAMERATE, INPUT_MASK, SCENE_ABBREVS


EVENT_FPS = 24000 / 1001


def timestamp_ms(node):
  """Read an XML timestamp in either the DOM compiler or ElementTree editor."""
  if node is None:
    return 0
  attr = node.getAttribute if hasattr(node, 'getAttribute') else node.get
  frame = attr('frame')
  if frame not in (None, ''):
    return round(int(frame) * 1000 / FRAMERATE)
  return (int(attr('min') or 0) * 60000 + int(attr('second') or 0) * 1000
          + int(attr('ms') or 0))


def playback_frame(node, fps=EVENT_FPS):
  """Quantize absolute LD boundaries exactly as the 4:5 video conversion does."""
  if node is None:
    return 0
  attr = node.getAttribute if hasattr(node, 'getAttribute') else node.get
  frame = attr('frame')
  if frame not in (None, ''):
    if fps == EVENT_FPS:
      return int(frame) * 4 // 5
    return int(int(frame) * fps / FRAMERATE)
  return int(timestamp_ms(node) * fps / 1000)


'''
debugfile = open('debug.log', 'wb')
debugfile.close()
logging.basicConfig( filename='debug.log',
                    level=logging.DEBUG,
                    format='%(message)s')
'''

logging.basicConfig( level=logging.INFO, format='%(message)s')

options = {}

def main():
  options = UserOptions( sys.argv, {
    'infile'        : {
      'value'            : '',
      'type'            : 'str'
      },
    'outfolder'        : {
      'value'            : '.',
      'type'            : 'str'
      },
    'appendincludes' : {
      'value'            : True,
      'type'             : 'bool'
      },
    'convertedoutfolder'    : {
      'value'            : '',
      'type'            : 'str'
      },
    'convertedframefolder'    : {
      'value'            : '',
      'type'            : 'str'
      },      
    'chapter'        : {
      'value'            : '',
      'type'            : 'str'
      },
    'enumchapter'        : {
      'value'            : '',
      'type'            : 'str'
      },
    'chapternumber'        : {
      'value'            : 0,
      'type'            : 'int',
      'min'                : 0,
      'max'                : 65535
      },            
    'chapterfolder'        : {
      'value'            : '',
      'type'            : 'str'
      },
    'chapterlabel'        : {
      'value'            : '',
      'type'            : 'str'
      },      
    'videofile'        : {
      'value'            : '',
      'type'            : 'str'
      },      
    'fps'        : {
      'value'            : EVENT_FPS,
      'type'            : 'float',
      'min'                : 1.00,
      'max'                : 30.00
      },
  })

  logging.debug('xml parse start')
  if not os.path.exists(options.get('outfolder')):
    os.makedirs(options.get('outfolder'))

  #enumerate chapters — determine chapternumber from alphabetical position among all event XMLs
  # This matches generate_msu_data.py's sorted(os.listdir()) ordering for MSU-1 chapter IDs
  import glob
  options.manualSet('chapter', os.path.basename(options.get('infile')).split('.')[0].replace('-', '_'))
  events_dir = os.path.dirname(options.get('infile'))
  all_xmls = sorted(glob.glob(os.path.join(events_dir, '*.xml')))
  all_chapter_names = [os.path.basename(f).split('.')[0].replace('-', '_') for f in all_xmls]
  current_chapter = options.get('chapter')
  if current_chapter in all_chapter_names:
    options.manualSet('chapternumber', all_chapter_names.index(current_chapter))
  else:
    logging.warning('Chapter %s not found in events dir, using fallback numbering' % current_chapter)
    existingChapters = [folder for root, dirs, names in os.walk(options.get('outfolder')) for folder in dirs if folder]
    options.manualSet('chapternumber', len(existingChapters))
  #options.manualSet('enumchapter', '%02d-%s' % (options.get('chapternumber'), os.path.basename(options.get('infile')).split('.')[0]))
  options.manualSet('chapterfolder', "%s/%s" % (options.get('outfolder'), options.get('chapter')))


  if not os.path.exists(options.get('chapterfolder')):
    os.makedirs(options.get('chapterfolder'))

  '''
  if 1 == 2:
    logging.debug('got target folder')
  else:
    logging.debug('target folder not present')
    
  '''

  events = parseEvents(options)

  
  
  chapterEvent = [event for event in events if event.type == 'chapter'].pop()

  # Use the XML chapter name attribute for assembly labels (what other chapters reference as resultTarget).
  # This may differ from the filename-derived name used for folder paths.
  chapterLabel = chapterEvent.name if chapterEvent.name else options.get('chapter')
  if chapterLabel != options.get('chapter'):
    logging.info('Chapter label from XML (%s) differs from filename (%s), using XML name for labels.' % (chapterLabel, options.get('chapter')))
  options.manualSet('chapterlabel', chapterLabel)

  if chapterEvent.frameend < chapterEvent.framestart:
    raise ValueError('Invalid chapter interval in %s' % chapterLabel)

  chapterIdFileName = "%s/chapter.id.%03d" % (options.get('chapterfolder'), options.get('chapternumber'))
  try:
    chapterIdFile = open(chapterIdFileName,'w')
    chapterIdFile.close()
  except IOError:
    logging.error('unable to access chapter id file %s.' % chapterIdFileName)
    sys.exit(1)

  if options.get('appendincludes'):
    updateChapterIncludeFile(chapterEvent, options)

  writeEventFile(events, options)

  #only write video frames/audio if video found
  if not options.get('videofile') == "":
    extractChapterVideo(chapterEvent, options)
      
    # extractChapterAudio(chapterEvent, options)

    optimizeVideoFrames(options)
    if not options.get('convertedoutfolder') == "" and not options.get('convertedframefolder') == "":
      copyConvertedFrames(chapterEvent, options)


  '''
  dummyFileName = "%s/%s.dummy" % (options.get('outfolder'), options.get('chapter'))
  try:
    dummyFile = open(dummyFileName,'w')
    dummyFile.close()
  except IOError:
    logging.error('unable to access input file %s.' % dummyFileName)
    sys.exit(1)
  '''
  
  logging.debug('exiting...')

'''
debug hack
'''
def copyConvertedFrames(chapter, options):
  logging.debug('copying converted frames')
  chapterOutDir = "%s/%s" % (options.get('convertedoutfolder'), options.get('chapter'))
  if not os.path.exists(chapterOutDir):
    os.makedirs(chapterOutDir)
  
  logging.debug('about to convert frames')
  chapterFrameNumber = 0
  for totalFrameNumber in range(chapter.framestart, chapter.frameend + 1):
    logging.debug('Processing copy frame %s' % totalFrameNumber)
    sourceBaseName = "%s/dragonslair_%06d.gfx_video" % (options.get('convertedframefolder'), totalFrameNumber + 1)
    targetBaseName = "%s/video_%06d.gfx_video" % (chapterOutDir, chapterFrameNumber + 1)
    for extension in ('tiles', 'tilemap', 'palette'):
      copyFile("%s.%s" % (sourceBaseName, extension), "%s.%s" % (targetBaseName, extension))
    chapterFrameNumber += 1

def copyFile(source, target):
    try:
      inFile = open(source, 'rb')
    except IOError:
      logging.error('unable to access input file %s.' % source)
      sys.exit(1)
    try:
      outFile = open(target, 'wb')
    except IOError:
      logging.error('unable to access output file %s.' % target)
      sys.exit(1)
    [outFile.write(byte) for byte in inFile.read()]
    inFile.close()
    outFile.close()


'''
write include file for wla-dx, spares me from defining script files manually
'''
def updateChapterIncludeFile(chapterEvent, options):
  chapterIdFileName = "%s/chapter.include" % options.get('outfolder')
  try:
    chapterIdFile = open(chapterIdFileName, 'a')
  except IOError:
    logging.error('Unable to access chapter ID file %s.' % chapterIdFileName)
    sys.exit(1)
  chapterIdFile.writelines(['.include "%s/chapter.script"\n' % options.get('chapterfolder')])
  chapterIdFile.close()

  # Also write data include file for superfree event data section
  chapterDataFileName = "%s/chapter_data.include" % options.get('outfolder')
  try:
    chapterDataFile = open(chapterDataFileName, 'a')
  except IOError:
    logging.error('Unable to access chapter data file %s.' % chapterDataFileName)
    sys.exit(1)
  chapterDataFile.writelines(['.include "%s/chapter.data"\n' % options.get('chapterfolder')])
  chapterDataFile.close()

'''
call ffmpeg to cut out relevant chapter from video file, generate single frame images
'''
def extractChapterVideo(chapterEvent, options):
    try:
      videoFile = open(options.get('videofile'), 'r')
    except IOError:
      logging.error('unable to find input video file %s.' % options.get('videofile'))
      sys.exit(1)

    timestart = "%02d:%02d:%02d.%03d" % (0, int(chapterEvent.timestart // (60 * 1000)), int((chapterEvent.timestart % (60 * 1000)) // 1000), int(chapterEvent.timestart % (1000)))
    duration = "%02d:%02d:%02d.%03d" % (0, int(chapterEvent.duration // (60 * 1000)), int((chapterEvent.duration % (60 * 1000)) // 1000), int(chapterEvent.duration % (1000)))

    # Use filter_complex to scale and quantize to 32 colors (2 SNES palettes)
    # stats_mode=single ensures a new palette is generated for each frame
    # paletteuse=new=1 ensures the new palette is applied to each frame
    # IMPORTANT: -ss must be BEFORE -i for fast seeking!
    cmd = "ffmpeg -y -ss %s -t %s -i \"%s\" -filter_complex \"scale=256:192[s];[s]split[s1][s2];[s1]palettegen=max_colors=32:stats_mode=single[p];[s2][p]paletteuse=new=1:dither=bayer\" -f image2 \"%s/video_%%06d.gfx_video.png\"" % (timestart, duration, options.get('videofile'), options.get('chapterfolder'))
    
    returnVal = os.system(cmd)
    if not 0 == returnVal:
      logging.error('Error while ripping chapter video frames, ffmpeg return code: %s.' % returnVal)
      sys.exit(1)

'''
call ffmpeg to cut out relevant chapter from video file, generate audio tracks
'''
def extractChapterAudio(chapterEvent, options):
    try:
      videoFile = open(options.get('videofile'), 'r')
    except IOError:
      logging.error('unable to find input video file %s.' % options.get('videofile'))
      sys.exit(1)

    timestart = "%02d:%02d:%02d.%03d" % (0, int(chapterEvent.timestart // (60 * 1000)), int((chapterEvent.timestart % (60 * 1000)) // 1000), int(chapterEvent.timestart % (1000)))
    duration = "%02d:%02d:%02d.%03d" % (0, int(chapterEvent.duration // (60 * 1000)), int((chapterEvent.duration % (60 * 1000)) // 1000), int(chapterEvent.duration % (1000)))

    returnVal = os.system("ffmpeg -y -ss %s -t %s -i %s -acodec pcm_s16le -ar 44100 -ac 2 %s/audio.sfx_video.wav" % (timestart, duration, options.get('videofile'), options.get('chapterfolder')))
    if not 0 == returnVal:
      logging.error('Error while ripping chapter audio, ffmpeg return code: %s.' % returnVal)
      sys.exit(1)      
'''
use gimp script(must be located in "$HOME/.gimp2.6/scripts/, or wherever gimp expects scheme scripts") to post-process video frames(smoothen out and color-reduce)
'''
def optimizeVideoFrames(options):
    logging.info('Optimizing video frames using superfamiconv...')
    # chapterOutDir = "%s/%s" % (options.get('convertedoutfolder'), options.get('chapter'))
    # if not os.path.exists(chapterOutDir):
    #     os.makedirs(chapterOutDir)

    # Use gfx_converter.py which wraps superfamiconv
    # We need to iterate over all extracted PNGs in chapterfolder
    # Filename format: video_XXXXXX.gfx_video.png
    
    chapterFolder = options.get('chapterfolder')
    png_files = [f for f in os.listdir(chapterFolder) if f.endswith('.gfx_video.png')]
    
    if not png_files:
        logging.warning("No video frames found to optimize in %s" % chapterFolder)
        return

    # Path to gfx_converter.py
    # Assuming we are running from project root or tools dir
    # We need absolute path or relative to CWD
    # The makefile calls it as ./tools/gfx_converter.py
    
    # We will use subprocess to call it
    gfx_converter = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'gfx_converter.py')
    
    for png_file in png_files:
        full_png_path = os.path.join(chapterFolder, png_file)
        # Output base: video_XXXXXX.gfx_video (without .png)
        # But copyConvertedFrames expects them in convertedframefolder?
        # Wait, copyConvertedFrames copies FROM convertedframefolder TO convertedoutfolder
        # But extractChapterVideo extracts TO chapterfolder.
        # So we should convert IN PLACE or to convertedframefolder?
        
        # Original code:
        # extractChapterVideo -> chapterfolder
        # optimizeVideoFrames -> chapterfolder (in place)
        # copyConvertedFrames -> copies from convertedframefolder (???)
        
        # Wait, copyConvertedFrames (line 162) reads from options.get('convertedframefolder')
        # But extractChapterVideo writes to options.get('chapterfolder')
        # This implies convertedframefolder and chapterfolder might be the same?
        # OR there was a step missing in original code.
        
        # Let's assume we want to output to chapterfolder, and copyConvertedFrames is legacy/wrong for this flow.
        # We will modify copyConvertedFrames too if needed.
        # For now, let's output the .tiles/.map/.pal to chapterfolder.
        
        outfilebase = os.path.splitext(full_png_path)[0] # removes .png
        
        cmd = [
            sys.executable, gfx_converter,
            '--tool', 'gracon',
            # '--pad-to-32x32', # gracon does this natively
            '-palettes', '2',
            '-infile', full_png_path,
            '-outfilebase', outfilebase
        ]
        
        # logging.debug("Running: %s" % " ".join(cmd))
        try:
            subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except subprocess.CalledProcessError as e:
            logging.error("Error converting frame %s: %s" % (png_file, e))
            sys.exit(1)
            
    logging.info("Optimized %d frames." % len(png_files))



# The pause screen uses a one-based scene ID. After entering a scene the
# linear router's zero-based index of the next scene has the same value.
SCENE_INDEX_MAP = {
  prefix + '_start_alive': index
  for index, prefix in enumerate(SCENE_ABBREVS.values(), 1)
}


def is_death_chapter(events_dir, chapter_name):
  """Death animations can chain to another chapter before lastcheckpoint."""
  for name in (chapter_name, chapter_name.replace('_', '-')):
    xml_path = os.path.join(events_dir, '%s.xml' % name)
    if os.path.exists(xml_path):
      try:
        root = ET.parse(xml_path).getroot()
      except (OSError, ET.ParseError):
        return False
      for chapter in root.iter('chapter'):
        # Only inspect chapter-level metadata. A playable chapter can contain
        # individual direction events that lead to death.
        if chapter.find("params/*[@key='kills_player'][@value='1']") is not None:
          return True
        if (chapter.find('result/lastcheckpoint') is not None or
            chapter.find('result/restartchapter') is not None):
          return True
      return False
  return False

def select_prompt(events_dir, visible_prompts, result, target, start_frame, end_frame):
  """In XML order, record each visible prompt in the chapter's list."""
  if start_frame >= end_frame or result in ('lastcheckpoint', 'restartchapter'):
    return False
  target = (target or 'none').replace('-', '_')
  if result == 'playchapter' and target != 'none' and is_death_chapter(events_dir, target):
    return False

  # Preserve Lua order and show one sprite for equivalent choices.
  for prev_result, prev_target, start, end in visible_prompts:
    if prev_result == result and prev_target == target and start <= start_frame and end >= end_frame:
      return False
  visible_prompts.append((result, target, start_frame, end_frame))
  return True

def validate_input_choices(chapter, events, events_dir):
  """The ROM tracks one deadline, accepted target and wrong mask per move."""
  decision = None
  for event in events:
    if event.type != 'direction_generic':
      continue
    if not chapter.framestart <= event.framestart < event.frameend <= chapter.frameend:
      raise ValueError('%s: direction outside its chapter or shorter than a frame' % chapter.name)
    if (chapter.result != 'playchapter' or event.result != 'playchapter'
        or event.resultname == 'none' or is_death_chapter(events_dir, event.resultname)):
      raise ValueError('%s: moves require a playable success target and chapter failure target' % chapter.name)
    choice = (event.framestart, event.frameend, event.resultname, event.arg1)
    if decision is not None and decision != choice:
      raise ValueError('%s: all alternatives must share timing, target and wrong_mask' % chapter.name)
    decision = choice


def writeEventFile(events, options):
  chapterLabel = options.get('chapterlabel')
  chapterFolder = options.get('chapterfolder')
  chapterEvent = [event for event in events if event.type == 'chapter'].pop()

  # Write chapter.script (code only - stays in bank 0 scripts section)
  # Uses chapterLabel (from XML name attribute) for assembly labels
  try:
    scriptFile = open("%s/chapter.script" % chapterFolder, 'w')
  except IOError:
    logging.error('unable to access output file %s/chapter.script.' % chapterFolder)
    sys.exit(1)
  scriptFile.write("/**\n* this file has been auto-generated.\n*/\n\n")
  scriptFile.write("    CHAPTER %s\n" % chapterLabel)
  scriptFile.write("    .dw %s.events\n" % chapterLabel)
  scriptFile.write("    .db :%s.events\n\n" % chapterLabel)

  # Inject scene index setting for _start_alive chapters
  if chapterLabel in SCENE_INDEX_MAP:
    scene_idx = SCENE_INDEX_MAP[chapterLabel]
    scriptFile.write("    sep #$20\n")
    scriptFile.write("    lda #%d\n" % scene_idx)
    scriptFile.write("    sta.w GLOBAL.currentScene\n")
    scriptFile.write("    rep #$20\n")
    scriptFile.write("    lda #%d\n" % scene_idx)
    scriptFile.write("    sta.w GLOBAL.sceneRow\n\n")

  scriptFile.write("    DIE\n")
  scriptFile.close()

  # Write chapter.data (event data - goes in superfree section, any bank)
  try:
    dataFile = open("%s/chapter.data" % chapterFolder, 'w')
  except IOError:
    logging.error('unable to access output file %s/chapter.data.' % chapterFolder)
    sys.exit(1)
  events_dir = os.path.dirname(options.get('infile'))
  visible_prompts = []
  records = []
  for event in events:
    result = event.result
    resultname = event.resultname
    startframe = min(0xFFFF, max(0, event.framestart - chapterEvent.framestart))
    endframe = min(0xFFFF, max(0, event.frameend - chapterEvent.framestart))
    arg1_val = event.arg1
    if event.type == 'direction_generic' and event.arg0 != '0' and not (int(arg1_val) & 2):
      if not select_prompt(events_dir, visible_prompts, result, resultname, startframe, endframe):
        arg1_val = str(int(arg1_val) | 2)
    records.append((event.type, startframe, endframe, result, resultname, event.arg0, arg1_val))

  # The chapter's final argument caps overlap skipping in Msu1.playVideo.
  # Zero means no prompts. Adding one also protects prompts starting on frame 0.
  skip_limit = min((start + 1 for _, _, start, _ in visible_prompts), default=0)
  dataFile.write("%s.events:\n" % chapterLabel)
  for record in records:
    if record[0] == 'chapter':
      record = (*record[:-1], skip_limit)
    dataFile.write("    .dw Event.%s.CLS.PTR, $%04x, $%04x, EventResult.%s, %s, %s, %s\n" % record)
  dataFile.write("    .dw 0\n")
  dataFile.close()


def parseEvents(options):
  try:
    with open(options.get('infile'), 'rb') as xmlFile:
      xmlDom = xml.dom.minidom.parseString(xmlFile.read())
  except IOError:
    logging.error('unable to read input xml file %s.' % options.get('infile'))
    sys.exit(1)
  except xml.parsers.expat.ExpatError:
    logging.error('unable to parse xml file %s.' % options.get('infile'))
    sys.exit(1)
  
  eventList = []
  for chapter in xmlDom.getElementsByTagName('chapter'):
    eventList.append(Event(chapter, options))
    for event in chapter.getElementsByTagName('event'):
      eventList.append(Event(event, options))

  # XML order breaks ties between equivalent prompts.
  validate_input_choices(eventList[0], eventList, os.path.dirname(options.get('infile')))
  return eventList


def debugLog( data, message = '' ):
    logging.debug( message )
    debugLogRecursive( data, '' )


def debugLogExit( data, message = '' ):
    logging.debug( message )
    debugLogRecursive( data, '' )
    sys.exit()


def debugLogRecursive( data, nestStr ):
  nestStr += ' '
  if type( data ) is dict:
    logging.debug( '%s dict{' % nestStr )    
    for k, v in data.items():
      logging.debug( ' %s %s:' % tuple( [nestStr, k] ) )
      debugLogRecursive( v, nestStr )
    logging.debug( '%s }' % nestStr )

  elif type( data ) is list:
    logging.debug( '%s list[' % nestStr )
    for v in data:
      debugLogRecursive( v, nestStr )
    logging.debug( '%s ]' % nestStr )

  else:
    if type( data ) is int:
      logging.debug( ' %s 0x%x %s ' % ( nestStr, data, type( data ) ) )
    else:
      logging.debug( ' %s "%s" %s' % ( nestStr, data, type( data ) ) )


class Event():
  def __init__( self, domElement, options ):
    self.type = domElement.tagName if domElement.tagName == 'chapter' else domElement.getAttribute('type')
    self.name = domElement.getAttribute('name')
    self.fps = options.get('fps')

    self.arg0 = '0'
    self.arg1 = '0'
    self.arg2 = '0'

    timeline = self.__getImmediateChildByTagName(domElement, 'timeline')
    start = self.__getImmediateChildByTagName(timeline, 'timestart') or None
    end = self.__getImmediateChildByTagName(timeline, 'timeend') or None
    self.timestart = timestamp_ms(start)
    self.timeend = timestamp_ms(end)
    self.duration = max(0, self.timeend - self.timestart)
    self.framestart = playback_frame(start, self.fps)
    self.frameend = playback_frame(end, self.fps)

    resultparent = self.__getImmediateChildByTagName(domElement, 'result')
    if False != resultparent:
      result = [result for result in resultparent.childNodes if result.nodeType == result.ELEMENT_NODE].pop()
      self.result = result.tagName
      self.resultname = result.getAttribute('name') if result.getAttribute('name') else 'none'
    else:
      self.result = 'none'
      self.resultname = 'none'
      
    paramsparent = self.__getImmediateChildByTagName(domElement, 'params')
    self.parameters = {}
    if False != paramsparent:
      for param in [param for param in paramsparent.childNodes if param.nodeType == param.ELEMENT_NODE]:
        self.parameters[param.getAttribute('key')] = param.getAttribute('value')

    if self.type == 'chapter':
      self.arg0 = options.get('chapternumber')
      self.arg1 = self.parameters.get('cockpit', '0')

    self.__normalize_type()

    self.type = self.__sanitizeName(self.type)
    self.name = self.__sanitizeName(self.name)
    self.result = self.__sanitizeName(self.result)
    self.resultname = self.__sanitizeName(self.resultname)

  def __getImmediateChildByTagName(self, domElement, childName):
    try:
      return [child for child in domElement.getElementsByTagName(childName) if child.parentNode == domElement].pop()
    except IndexError:
      return False


  def toString(self):
    return "EVENT Event.%s $%04x $%04x EventResult.%s EventTarget.%s" % (self.type, self.framestart, self.frameend, self.result, self.resultname)

  def __sanitizeName(self, name):
    return name.replace('-', '_')

  def __normalize_type(self):
    direction_lut = {
      'left': 'JOY_DIR_LEFT',
      'right': 'JOY_DIR_RIGHT',
      'up': 'JOY_DIR_UP',
      'down': 'JOY_DIR_DOWN',
      'action': 'JOY_BUTTON_A',
      'feet': 'JOY_BUTTON_B',
    }

    room_transition_lut = {
      'enter_room': 0,
      'enter_room_left': 1,
      'enter_room_right': 2,
      'enter_room_up': 3,
      'enter_room_down': 4,
      'enter_room_upleft': 5,
      'start_alive': 6,
      'start_dead': 7,
    }

    if self.type == 'direction':
      direction = self.parameters['type']
      self.arg0 = direction_lut[direction]
      # High bits are wrong SNES inputs. Reserve the low bits for prompt flags.
      wrong = int(self.parameters.get('wrong_mask', 0))
      correct = INPUT_MASK['hands' if direction == 'action' else direction]
      if wrong & ~sum(INPUT_MASK.values()) or wrong & correct:
        raise ValueError('Invalid wrong_mask for %s: %s' % (direction, wrong))
      self.arg1 = str(wrong)
      self.type = 'direction_generic'
    elif self.type in room_transition_lut:
      self.arg0 = room_transition_lut[self.type]
      self.type = 'room_transition'
    elif self.type.startswith('seq') and self.type[3:].isdigit():
      self.arg0 = self.type[3:]
      self.type = 'seq_generic'
    elif self.type == "macro":
      self.type = "%s-%s" % (self.type, self.name)
    
    
class UserOptions():
  def __init__( self, args, defaults ):
    self.__options = self.__parseUserArguments(args, defaults)

  def get( self, option ):
    if option in self.__options:
      return self.__options[option]['value']
    else:
      logging.error( 'Invalid option %s requested.' % option )
      sys.exit(1)

  def manualSet( self, option, value ):
    self.__options[option]['value'] = value


  def __parseUserArguments( self, args, defaults ):
    if "-h" in args or "--help" in args:
        self.__print_help(defaults)
        sys.exit(0)

    options = defaults
      
    for i in range( len( args ) ):
      if args[i][1:] in defaults:
        options[args[i][1:]]['value'] = args[i+1]
    return self.__sanitizeOptions( options )

  def __print_help(self, defaults):
      print("Usage: script.py [options]")
      print("\nOptions:")
      for key, value in defaults.items():
          default_val = value.get("value", "")
          help_text = f"  -{key:<15} Type: {value['type']:<8} Default: {default_val}"
          if "min" in value and "max" in value:
              help_text += f" (Range: {value['min']}-{value['max']})"
          print(help_text)


  def __sanitizeOptions( self, options ):
    for optionName, optionValue in options.items():
      sanitizerLUT = self.__getSanitizerLUT()
      options[optionName] = sanitizerLUT[optionValue['type']]( optionName, optionValue )    
    return options


  def __sanitizeInt( self, optionName, optionValue ):
    if type( optionValue['value'] ) is not int:
      try:
        optionValue['value'] = int( optionValue['value'], 10 )
      except ( TypeError, ValueError ):
        logging.error( 'Invalid argument %s for option -%s.' % ( optionValue['value'], optionName ) )
        sys.exit(1)
    if optionValue['value'] < optionValue['min'] or optionValue['value'] > optionValue['max']:
        logging.error( 'Argument %s for option -%s is out of allowed range %s - %s.' % ( optionValue['value'], optionName, optionValue['min'], optionValue['max'] ) )
        sys.exit(1)
    return optionValue

  def __sanitizeFloat( self, optionName, optionValue ):
    if type( optionValue['value'] ) is not float:
      try:
        optionValue['value'] = float( optionValue['value'] )
      except ( TypeError, ValueError ):
        logging.error( 'Invalid argument %s for option -%s.' % ( optionValue['value'], optionName ) )
        sys.exit(1)
    if optionValue['value'] < optionValue['min'] or optionValue['value'] > optionValue['max']:
        logging.error( 'Argument %s for option -%s is out of allowed range %s - %s.' % ( optionValue['value'], optionName, optionValue['min'], optionValue['max'] ) )
        sys.exit(1)
    return optionValue

  def __sanitizeHex( self, optionName, optionValue ):
    if type( optionValue['value'] ) is not int:
      try:
        optionValue['value'] = int( optionValue['value'], 16 )
      except ( TypeError, ValueError ):
        logging.error( 'Invalid argument %s for option -%s.' % ( optionValue['value'], optionName ) )
        sys.exit(1)
    if optionValue['value'] < optionValue['min'] or optionValue['value'] > optionValue['max']:
        logging.error( 'Argument %s for option -%s is out of allowed range %s - %s.' % ( optionValue['value'], optionName, optionValue['min'], optionValue['max'] ) )
        sys.exit(1)
    return optionValue
    
    
  def __sanitizeStr( self, optionName, optionValue ):
    if len( optionValue ) < 1:
        logging.error( 'Argument %s for option -%s is invalid.' % ( optionValue['value'], optionName ) )
        sys.exit(1)
    return optionValue


  def __sanitizeBool( self, optionName, optionValue ):
    if type( optionValue['value'] ) is str:
      if optionValue['value'] not in ( 'on', 'off' ):
        logging.error( 'Argument %s for option -%s is invalid. Only on and off are allowed.' % ( optionValue['value'], optionName ) )
        sys.exit(1)
      optionValue['value'] = True if optionValue['value'] == 'on' else False
    return optionValue
    
    
  def __getSanitizerLUT(self):
    return {
      'int'    : self.__sanitizeInt,
      'float'    : self.__sanitizeFloat,
      'hex'    : self.__sanitizeHex,
      'str'    : self.__sanitizeStr,
      'bool'    : self.__sanitizeBool
    }    

if __name__ == "__main__":
    main()

